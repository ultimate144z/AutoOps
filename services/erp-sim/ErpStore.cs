using System.Data;
using System.Security.Cryptography;
using System.Text.Json;
using Microsoft.EntityFrameworkCore;

namespace ErpSim;

internal sealed class ApiFault(int status, string code) : Exception(code)
{
    public int Status { get; } = status;
    public string Code { get; } = code;
}

internal sealed class ErpStore(ErpDatabase database, TimeProvider clock)
{
    private const int SnapshotLimit = 1000;
    private static readonly JsonSerializerOptions Json = new(JsonSerializerDefaults.Web);

    public async Task<bool> IsReady(CancellationToken cancellation) =>
        await database.Ledger.AsNoTracking().AnyAsync(row => row.Id == 1, cancellation);

    public async Task<PurchaseOrderDocument?> GetOrder(string id, CancellationToken cancellation)
    {
        var row = await database.Orders.AsNoTracking().SingleOrDefaultAsync(order => order.Id == id, cancellation);
        return row is null ? null : Deserialize<PurchaseOrderDocument>(row.Document);
    }

    public async Task<PurchaseOrderDocument[]> ListOrders(string? vendorId, string? status, CancellationToken cancellation)
    {
        var query = database.Orders.AsNoTracking();
        if (vendorId is not null)
            query = query.Where(row => row.VendorId == vendorId);
        if (status is not null)
            query = query.Where(row => row.Status == status);
        var rows = await query.OrderBy(row => row.Id).Take(SnapshotLimit + 1).ToArrayAsync(cancellation);
        return Bounded(rows).Select(row => Deserialize<PurchaseOrderDocument>(row.Document)).ToArray();
    }

    public async Task<PurchaseOrderDocument> AddOrder(PurchaseOrderDocument order, CancellationToken cancellation)
    {
        await using var transaction = await database.Database.BeginTransactionAsync(cancellation);
        var ledger = await LockLedger(cancellation);
        if (await database.Orders.AnyAsync(row => row.Id == order.Id, cancellation))
            throw new ApiFault(409, "purchase_order_already_exists");
        database.Orders.Add(new OrderRow(order.Id, order.VendorId, order.Status, Serialize(order)));
        ledger.Version++;
        await database.SaveChangesAsync(cancellation);
        await transaction.CommitAsync(cancellation);
        return order;
    }

    public async Task<InvoiceView?> GetInvoice(string id, CancellationToken cancellation)
    {
        var row = await database.Invoices.AsNoTracking().SingleOrDefaultAsync(invoice => invoice.Id == id, cancellation);
        return row is null ? null : View(row);
    }

    public async Task<InvoiceView[]> ListInvoices(string? status, CancellationToken cancellation)
    {
        var query = database.Invoices.AsNoTracking();
        if (status is not null)
            query = query.Where(row => row.Status == status);
        return Bounded(await query.OrderBy(row => row.Id).Take(SnapshotLimit + 1).ToArrayAsync(cancellation))
            .Select(View).ToArray();
    }

    public async Task<InvoiceView> AddInvoice(InvoiceDocument invoice, CancellationToken cancellation)
    {
        await using var transaction = await database.Database.BeginTransactionAsync(cancellation);
        var ledger = await LockLedger(cancellation);
        if (await database.Invoices.AnyAsync(row => row.Id == invoice.Id, cancellation))
            throw new ApiFault(409, "invoice_id_already_exists");
        var row = new InvoiceRow
        {
            Id = invoice.Id,
            VendorId = invoice.VendorId,
            InvoiceNumber = invoice.InvoiceNumber.Trim().ToUpperInvariant(),
            Status = "PENDING",
            Version = 1,
            Document = Serialize(invoice),
        };
        database.Invoices.Add(row);
        ledger.Version++;
        await database.SaveChangesAsync(cancellation);
        await transaction.CommitAsync(cancellation);
        return View(row);
    }

    public async Task<ReceiptDocument[]> ListReceipts(string purchaseOrderId, CancellationToken cancellation) =>
        await ReceiptsFor([purchaseOrderId], cancellation);

    public async Task<ReceiptDocument> AddReceipt(ReceiptDocument receipt, string hash, CancellationToken cancellation)
    {
        await using var transaction = await database.Database.BeginTransactionAsync(cancellation);
        var ledger = await LockLedger(cancellation);
        var existing = await database.Receipts.SingleOrDefaultAsync(row => row.Number == receipt.DocumentNumber, cancellation);
        if (existing is not null)
        {
            if (existing.ContentHash != hash)
                throw new ApiFault(409, "document_number_reused_with_different_content");
            return Deserialize<ReceiptDocument>(existing.Document);
        }

        var orderIds = receipt.Items.Select(item => item.PurchaseOrderId).Distinct(StringComparer.Ordinal).ToArray();
        var orders = await database.Orders.Where(order => orderIds.Contains(order.Id)).ToArrayAsync(cancellation);
        var purchaseLines = orders.SelectMany(row => Deserialize<PurchaseOrderDocument>(row.Document).Lines
            .Select(line => (OrderId: row.Id, LineId: line.LineId, line.ItemId))).ToHashSet();
        if (receipt.Items.Any(item => !purchaseLines.Contains((item.PurchaseOrderId, item.PurchaseOrderLineId, item.ItemId))))
            throw new ApiFault(422, "receipt_purchase_order_line_unavailable");

        database.Receipts.Add(new ReceiptRow(receipt.DocumentNumber, hash, Serialize(receipt)));
        database.ReceiptOrders.AddRange(orderIds.Select(orderId => new ReceiptOrder(orderId, receipt.DocumentNumber)));
        ledger.Version++;
        await database.SaveChangesAsync(cancellation);
        await transaction.CommitAsync(cancellation);
        return receipt;
    }

    public async Task<MatchSnapshot?> Snapshot(string invoiceId, CancellationToken cancellation)
    {
        await using var transaction = await database.Database.BeginTransactionAsync(IsolationLevel.RepeatableRead, cancellation);
        var ledgerVersion = await database.Ledger.AsNoTracking().Where(row => row.Id == 1)
            .Select(row => row.Version).SingleAsync(cancellation);
        var invoice = await GetInvoice(invoiceId, cancellation);
        if (invoice is null)
            return null;
        var orderIds = invoice.Document.Lines.Where(line => line.PurchaseOrderId is not null)
            .Select(line => line.PurchaseOrderId!).Distinct(StringComparer.Ordinal).ToArray();
        var orders = await database.Orders.AsNoTracking()
            .Where(row => orderIds.Contains(row.Id) && row.VendorId == invoice.Document.VendorId)
            .OrderBy(row => row.Id).ToArrayAsync(cancellation);
        var receipts = await ReceiptsFor(orders.Select(row => row.Id).ToArray(), cancellation);
        var history = Bounded(await database.Invoices.AsNoTracking()
            .Where(row => row.VendorId == invoice.Document.VendorId && row.Id != invoiceId)
            .OrderBy(row => row.Id).Take(SnapshotLimit + 1).ToArrayAsync(cancellation));
        await transaction.CommitAsync(cancellation);
        return new MatchSnapshot(ledgerVersion, invoice,
            orders.Select(row => Deserialize<PurchaseOrderDocument>(row.Document)).ToArray(),
            receipts, history.Select(View).ToArray());
    }

    public async Task<ActionView?> GetAction(string id, CancellationToken cancellation)
    {
        var row = await database.Actions.AsNoTracking().SingleOrDefaultAsync(action => action.Id == id, cancellation);
        return row is null ? null : Deserialize<ActionView>(row.Result);
    }

    public async Task<ActionView> ApplyAction(string invoiceId, string action, string key, ActionRequest request,
        CancellationToken cancellation)
    {
        var payload = new
        {
            invoiceId, action, request.ExpectedInvoiceVersion, request.ExpectedLedgerVersion,
            Amount = request.Amount.HasValue ? ContractValidation.MinorUnits(request.Amount.Value) : null,
            request.ApproverId, request.ApproverRole, request.ReasonCode,
        };
        var payloadHash = Sha256(JsonSerializer.SerializeToUtf8Bytes(payload, Json));
        await using var transaction = await database.Database.BeginTransactionAsync(cancellation);
        var ledger = await LockLedger(cancellation);

        // Replay must precede freshness checks because the original action advanced both versions.
        var previous = await database.Actions.SingleOrDefaultAsync(row => row.Key == key, cancellation);
        if (previous is not null)
        {
            if (previous.RequestHash != payloadHash)
                throw new ApiFault(409, "idempotency_key_conflict");
            return Deserialize<ActionView>(previous.Result);
        }

        var invoice = await database.Invoices.SingleOrDefaultAsync(row => row.Id == invoiceId, cancellation);
        if (invoice is null)
            throw new ApiFault(404, "invoice_not_found");
        if (invoice.Version != request.ExpectedInvoiceVersion || ledger.Version != request.ExpectedLedgerVersion)
            throw new ApiFault(409, "erp_snapshot_changed");
        if (invoice.Status is not ("PENDING" or "HELD") || (invoice.Status == "HELD" && action == "hold"))
            throw new ApiFault(409, "invoice_status_conflict");

        var document = Deserialize<InvoiceDocument>(invoice.Document);
        if (request.Amount > document.Total ||
            (action == "short-pay" && request.Amount >= document.Total) ||
            (action == "release" && request.Amount != document.Total))
            throw new ApiFault(422, "amount_outside_invoice_bounds");
        if (action is "release" or "short-pay")
        {
            var duplicatePayment = await database.Invoices.AnyAsync(other => other.Id != invoice.Id &&
                other.VendorId == invoice.VendorId && other.InvoiceNumber == invoice.InvoiceNumber &&
                (other.Status == "RELEASED" || other.Status == "SHORT_PAID"), cancellation);
            if (duplicatePayment)
                throw new ApiFault(409, "duplicate_invoice_already_released");
        }

        invoice.Status = action switch
        {
            "hold" => "HELD",
            "release" => "RELEASED",
            "short-pay" => "SHORT_PAID",
            "reject" => "REJECTED",
            "credit-memo-request" => "CREDIT_REQUESTED",
            _ => throw new ApiFault(404, "unknown_invoice_action"),
        };
        invoice.Version++;
        ledger.Version++;
        var result = new ActionView(
            Guid.NewGuid().ToString("N"), invoice.Id, action, invoice.Status, request.Amount,
            invoice.Version, ledger.Version, request.ApproverId, request.ApproverRole,
            request.ReasonCode, clock.GetUtcNow());
        database.Actions.Add(new ActionRow(result.Id, invoice.Id, key, payloadHash, Serialize(result)));
        await database.SaveChangesAsync(cancellation);
        await transaction.CommitAsync(cancellation);
        return result;
    }

    public static string Sha256(byte[] bytes) => Convert.ToHexStringLower(SHA256.HashData(bytes));

    private async Task<ReceiptDocument[]> ReceiptsFor(string[] orderIds, CancellationToken cancellation)
    {
        var ids = database.ReceiptOrders.Where(row => orderIds.Contains(row.OrderId)).Select(row => row.Number);
        var receipts = Bounded(await database.Receipts.AsNoTracking().Where(row => ids.Contains(row.Number))
            .OrderBy(row => row.Number).Take(SnapshotLimit + 1).ToArrayAsync(cancellation));
        return receipts.Select(row => Deserialize<ReceiptDocument>(row.Document))
            .Select(document => document with
            {
                Items = document.Items.Where(item => orderIds.Contains(item.PurchaseOrderId, StringComparer.Ordinal)).ToArray(),
            }).ToArray();
    }

    private async Task<Ledger> LockLedger(CancellationToken cancellation)
    {
        // A single simulator-wide version also invalidates competing invoices on the same goods receipt.
        var rows = await database.Ledger.FromSqlRaw(
            """SELECT "Id", "Version" FROM erp.ledger WHERE "Id" = 1 FOR UPDATE""").ToArrayAsync(cancellation);
        return rows.Single();
    }

    private static T[] Bounded<T>(T[] rows) =>
        rows.Length <= SnapshotLimit ? rows : throw new ApiFault(422, "context_exceeds_simulator_limit");

    private static InvoiceView View(InvoiceRow row) =>
        new(Deserialize<InvoiceDocument>(row.Document), row.Status, row.Version);

    private static string Serialize<T>(T value) => JsonSerializer.Serialize(value, Json);

    private static T Deserialize<T>(string value) =>
        JsonSerializer.Deserialize<T>(value, Json) ?? throw new InvalidDataException("Missing ERP document payload.");
}
