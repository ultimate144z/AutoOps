using System.Net.Http.Headers;
using System.Text;
using System.Text.Json.Serialization;
using System.Xml;
using ErpSim;
using Microsoft.AspNetCore.Authentication;
using Microsoft.AspNetCore.Diagnostics;
using Microsoft.AspNetCore.Mvc;
using Microsoft.EntityFrameworkCore;
using Npgsql;

var builder = WebApplication.CreateBuilder(args);
var connectionString = builder.Configuration.GetConnectionString("Erp")
    ?? throw new InvalidOperationException("The ERP database connection is required.");
var databaseOptions = new NpgsqlConnectionStringBuilder(connectionString) { IncludeErrorDetail = false };
var credentials = new ServiceCredentials(builder.Configuration);
credentials.EnsureDistinct();

builder.WebHost.ConfigureKestrel(options =>
{
    options.AddServerHeader = false;
    options.Limits.MaxRequestBodySize = 128 * 1024;
    options.Limits.RequestHeadersTimeout = TimeSpan.FromSeconds(10);
});
builder.Services.AddSingleton(credentials);
builder.Services.AddSingleton(TimeProvider.System);
builder.Services.AddDbContext<ErpDatabase>(options => options.UseNpgsql(databaseOptions.ConnectionString));
builder.Services.AddScoped<ErpStore>();
builder.Services.AddProblemDetails();
builder.Services.AddExceptionHandler<ErpFaultHandler>();
builder.Services.AddOpenApi();
builder.Services.ConfigureHttpJsonOptions(options =>
{
    options.SerializerOptions.UnmappedMemberHandling = JsonUnmappedMemberHandling.Disallow;
    options.SerializerOptions.PropertyNameCaseInsensitive = false;
    options.SerializerOptions.RespectRequiredConstructorParameters = true;
    options.SerializerOptions.AllowDuplicateProperties = false;
});
builder.Services.AddAuthentication(ServiceCredentials.Scheme)
    .AddScheme<AuthenticationSchemeOptions, ServiceAuthenticationHandler>(ServiceCredentials.Scheme, _ => { });
builder.Services.AddAuthorizationBuilder()
    .AddPolicy(ServiceCredentials.Read, policy => policy.RequireClaim("erp_scope", ServiceCredentials.Read))
    .AddPolicy(ServiceCredentials.Ingest, policy => policy.RequireClaim("erp_scope", ServiceCredentials.Ingest))
    .AddPolicy(ServiceCredentials.Execute, policy => policy.RequireClaim("erp_scope", ServiceCredentials.Execute));

var app = builder.Build();
app.UseExceptionHandler();
app.UseAuthentication();
app.UseAuthorization();
app.MapOpenApi();
app.MapGet("/healthz", () => Results.Ok(new { status = "ok" })).ExcludeFromDescription();
app.MapGet("/readyz", async (ErpStore store, CancellationToken cancellation) =>
{
    try
    {
        if (await store.IsReady(cancellation))
            return Results.Ok(new { status = "ready" });
    }
    catch (NpgsqlException)
    {
        // Readiness reflects dependency state without exposing transport or database details.
    }
    return Results.StatusCode(StatusCodes.Status503ServiceUnavailable);
}).ExcludeFromDescription();

var api = app.MapGroup("/api/v1");
api.MapGet("/purchase-orders/{id}", async (string id, ErpStore store, CancellationToken cancellation) =>
    await store.GetOrder(RequiredIdentifier(id), cancellation) is { } order ? Results.Ok(order) : Results.NotFound())
    .RequireAuthorization(ServiceCredentials.Read).Produces<PurchaseOrderDocument>();
api.MapGet("/purchase-orders", async (string? vendorId, string? status, ErpStore store, CancellationToken cancellation) =>
{
    if (status is not (null or "OPEN" or "CLOSED"))
        throw new ApiFault(400, "invalid_purchase_order_status");
    return await store.ListOrders(vendorId is null ? null : RequiredIdentifier(vendorId), status, cancellation);
}).RequireAuthorization(ServiceCredentials.Read);
api.MapPost("/purchase-orders", async (PurchaseOrderDocument input, ErpStore store, CancellationToken cancellation) =>
{
    if (!ContractValidation.PurchaseOrder(input))
        throw new ApiFault(422, "invalid_purchase_order");
    var order = await store.AddOrder(input, cancellation);
    return Results.Created($"/api/v1/purchase-orders/{order.Id}", order);
}).RequireAuthorization(ServiceCredentials.Ingest).Produces<PurchaseOrderDocument>(201);

api.MapGet("/goods-receipts", async (string poId, ErpStore store, CancellationToken cancellation) =>
    await store.ListReceipts(RequiredIdentifier(poId), cancellation)).RequireAuthorization(ServiceCredentials.Read);
api.MapPost("/idoc/goods-receipts", async (HttpRequest request, ErpStore store, CancellationToken cancellation) =>
{
    if (!MediaTypeHeaderValue.TryParse(request.ContentType, out var contentType) ||
        (!string.Equals(contentType.MediaType, "application/xml", StringComparison.OrdinalIgnoreCase) &&
            !string.Equals(contentType.MediaType, "text/xml", StringComparison.OrdinalIgnoreCase)) ||
        (contentType.CharSet is not null && !contentType.CharSet.Trim('"').Equals("UTF-8", StringComparison.OrdinalIgnoreCase)))
        throw new ApiFault(415, "xml_utf8_required");
    if (request.ContentLength > IdocReader.MaximumBytes)
        throw new ApiFault(413, "goods_receipt_too_large");
    var buffer = new byte[IdocReader.MaximumBytes + 1];
    var count = await request.Body.ReadAtLeastAsync(buffer, buffer.Length, false, cancellation);
    if (count > IdocReader.MaximumBytes)
        throw new ApiFault(413, "goods_receipt_too_large");
    var bytes = buffer[..count];
    ReceiptDocument receipt;
    try
    {
        receipt = IdocReader.Read(bytes);
    }
    catch (Exception failure) when (failure is InvalidDataException or XmlException or DecoderFallbackException)
    {
        throw new ApiFault(422, "invalid_goods_receipt_xml");
    }
    var saved = await store.AddReceipt(receipt, ErpStore.Sha256(bytes), cancellation);
    return Results.Accepted(value: saved);
}).RequireAuthorization(ServiceCredentials.Ingest).Accepts<string>("application/xml").Produces<ReceiptDocument>(202);

api.MapGet("/invoices/{id}", async (string id, ErpStore store, CancellationToken cancellation) =>
    await store.GetInvoice(RequiredIdentifier(id), cancellation) is { } invoice ? Results.Ok(invoice) : Results.NotFound())
    .RequireAuthorization(ServiceCredentials.Read).Produces<InvoiceView>();
api.MapGet("/invoices", async (string? status, ErpStore store, CancellationToken cancellation) =>
{
    if (status is not (null or "PENDING" or "HELD" or "RELEASED" or "SHORT_PAID" or "REJECTED" or "CREDIT_REQUESTED"))
        throw new ApiFault(400, "invalid_invoice_status");
    return await store.ListInvoices(status, cancellation);
}).RequireAuthorization(ServiceCredentials.Read);
api.MapGet("/invoices/{id}/match-snapshot", async (string id, ErpStore store, CancellationToken cancellation) =>
    await store.Snapshot(RequiredIdentifier(id), cancellation) is { } snapshot ? Results.Ok(snapshot) : Results.NotFound())
    .RequireAuthorization(ServiceCredentials.Read).Produces<MatchSnapshot>();
api.MapPost("/invoices", async (InvoiceDocument input, ErpStore store, CancellationToken cancellation) =>
{
    if (!ContractValidation.Invoice(input))
        throw new ApiFault(422, "invalid_invoice");
    var invoice = await store.AddInvoice(input, cancellation);
    return Results.Created($"/api/v1/invoices/{invoice.Document.Id}", invoice);
}).RequireAuthorization(ServiceCredentials.Ingest).Produces<InvoiceView>(201);
api.MapPost("/invoices/{id}/actions/{action}", async (
    string id, string action, [FromHeader(Name = "Idempotency-Key")] string? key,
    ActionRequest input, ErpStore store, CancellationToken cancellation) =>
{
    if (action is not ("hold" or "release" or "short-pay" or "reject" or "credit-memo-request"))
        throw new ApiFault(404, "unknown_invoice_action");
    if (!ContractValidation.Key(key))
        throw new ApiFault(400, "valid_idempotency_key_required");
    if (!ContractValidation.Action(action, input))
        throw new ApiFault(422, "invalid_action_payload");
    return Results.Ok(await store.ApplyAction(RequiredIdentifier(id), action, key!, input, cancellation));
}).RequireAuthorization(ServiceCredentials.Execute).Produces<ActionView>();
api.MapGet("/actions/{id}", async (string id, ErpStore store, CancellationToken cancellation) =>
    await store.GetAction(RequiredIdentifier(id), cancellation) is { } action ? Results.Ok(action) : Results.NotFound())
    .RequireAuthorization(ServiceCredentials.Execute).Produces<ActionView>();
app.Run();

static string RequiredIdentifier(string value) =>
    ContractValidation.Identifier(value) ? value : throw new ApiFault(400, "invalid_identifier");

internal sealed class ErpFaultHandler(IProblemDetailsService problems) : IExceptionHandler
{
    public async ValueTask<bool> TryHandleAsync(HttpContext context, Exception exception, CancellationToken cancellationToken)
    {
        if (exception is not ApiFault fault)
            return false;
        context.Response.StatusCode = fault.Status;
        return await problems.TryWriteAsync(new ProblemDetailsContext
        {
            HttpContext = context,
            ProblemDetails = new ProblemDetails
            {
                Status = fault.Status,
                Title = "ERP request rejected",
                Extensions = { ["code"] = fault.Code },
            },
        });
    }
}
