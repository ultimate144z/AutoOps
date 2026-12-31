using System.Globalization;
using System.Text.RegularExpressions;

namespace ErpSim;

public sealed record PurchaseOrderDocument(
    string Id, string VendorId, string Currency, string Status, DateOnly OrderedOn,
    DateOnly DeliveryDueOn, decimal TaxRatePct, decimal FreightLimit, PurchaseOrderLine[] Lines);

public sealed record PurchaseOrderLine(
    string LineId, string ItemId, string ItemClass, decimal Quantity, decimal UnitPrice, string Unit,
    Dictionary<string, decimal>? UnitFactors = null);

public sealed record InvoiceDocument(
    string Id, string InvoiceNumber, string VendorId, string Currency, DateOnly IssuedOn,
    decimal Tax, decimal Freight, decimal Total, InvoiceLine[] Lines, string? Note = null,
    int? DiscountWindowDays = null);

public sealed record InvoiceLine(
    string? PurchaseOrderId, string? PurchaseOrderLineId, decimal Quantity, decimal UnitPrice,
    string Unit, decimal LineTotal);

public sealed record ReceiptDocument(string DocumentNumber, DateOnly PostedOn, ReceiptItem[] Items);

public sealed record ReceiptItem(
    string PurchaseOrderId, string PurchaseOrderLineId, string ItemId, string Movement,
    decimal Quantity, string Unit, string? Note);

public sealed record ActionRequest(
    long ExpectedLedgerVersion, long ExpectedInvoiceVersion, decimal? Amount,
    string? ApproverId, string? ApproverRole, string ReasonCode);

public sealed record InvoiceView(InvoiceDocument Document, string Status, long Version);

public sealed record ActionView(
    string Id, string InvoiceId, string Action, string Status, decimal? Amount,
    long InvoiceVersion, long LedgerVersion, string? ApproverId, string? ApproverRole,
    string ReasonCode, DateTimeOffset RecordedAt);

public sealed record MatchSnapshot(
    long LedgerVersion, InvoiceView Invoice, PurchaseOrderDocument[] Orders,
    ReceiptDocument[] Receipts, InvoiceView[] History);

internal static partial class ContractValidation
{
    private const decimal DecimalLimit = 1_000_000_000_000m;
    private const int MaximumLines = 1000;
    private static readonly HashSet<string> Currencies = ["USD", "EUR", "CAD", "GBP"];

    [GeneratedRegex(@"\A[A-Za-z0-9][A-Za-z0-9._-]{0,63}\z", RegexOptions.CultureInvariant)]
    private static partial Regex IdentifierPattern();

    [GeneratedRegex(@"\A[A-Z][A-Z0-9]{0,7}\z", RegexOptions.CultureInvariant)]
    private static partial Regex UnitPattern();

    [GeneratedRegex(@"\A[a-f0-9]{64}\z", RegexOptions.CultureInvariant)]
    private static partial Regex IdempotencyKeyPattern();

    public static bool Identifier(string? value) =>
        value is not null && value.Length <= 64 && IdentifierPattern().IsMatch(value);

    public static bool Unit(string? value) =>
        value is not null && value.Length <= 8 && UnitPattern().IsMatch(value);

    public static bool Key(string? value) =>
        value is not null && value.Length == 64 && IdempotencyKeyPattern().IsMatch(value);

    public static bool Number(decimal value, int scale = 6) =>
        value >= 0 && value < DecimalLimit && value == decimal.Round(value, scale);

    public static bool Positive(decimal value) => value > 0 && Number(value);

    public static bool PurchaseOrder(PurchaseOrderDocument order) =>
        Identifier(order.Id) && Identifier(order.VendorId) && Currencies.Contains(order.Currency) &&
        order.Status is "OPEN" or "CLOSED" && order.OrderedOn != default &&
        order.DeliveryDueOn >= order.OrderedOn && Number(order.TaxRatePct) && order.TaxRatePct <= 100 &&
        Number(order.FreightLimit, 2) && order.Lines is { Length: >= 1 and <= MaximumLines } &&
        order.Lines.All(line => line is not null && Identifier(line.LineId) && Identifier(line.ItemId) && Identifier(line.ItemClass) &&
            Unit(line.Unit) && Positive(line.Quantity) && Number(line.UnitPrice) &&
            (line.UnitFactors is null ||
                (line.UnitFactors.Count <= 20 && !line.UnitFactors.ContainsKey(line.Unit) &&
                    line.UnitFactors.All(pair => Unit(pair.Key) && Positive(pair.Value))))) &&
        order.Lines.Select(line => line.LineId).Distinct(StringComparer.Ordinal).Count() == order.Lines.Length;

    public static bool Invoice(InvoiceDocument invoice) =>
        Identifier(invoice.Id) && Identifier(invoice.VendorId) && Currencies.Contains(invoice.Currency) &&
        invoice.InvoiceNumber is { Length: >= 1 and <= 64 } number && number.Trim().Length > 0 &&
        number.All(character => character is >= ' ' and <= '~') && invoice.IssuedOn != default &&
        Number(invoice.Tax, 2) && Number(invoice.Freight, 2) && Number(invoice.Total, 2) &&
        (invoice.Note is null || invoice.Note.Length <= 2000) &&
        invoice.DiscountWindowDays is null or (>= 1 and <= 365) &&
        invoice.Lines is { Length: >= 1 and <= MaximumLines } &&
        invoice.Lines.All(line => line is not null && Positive(line.Quantity) && Number(line.UnitPrice) &&
            Number(line.LineTotal, 2) && Unit(line.Unit) &&
            ((line.PurchaseOrderId is null && line.PurchaseOrderLineId is null) ||
                (Identifier(line.PurchaseOrderId) && Identifier(line.PurchaseOrderLineId))));

    public static bool Action(string action, ActionRequest request) =>
        request.ExpectedLedgerVersion > 0 && request.ExpectedInvoiceVersion > 0 &&
        Identifier(request.ReasonCode) &&
        (request.ApproverRole == "SYSTEM"
            ? action == "release" && request.ApproverId is null && request.ReasonCode == "CLEAN_MATCH"
            : request.ApproverRole is "AP_CLERK" or "AP_MANAGER" or "CONTROLLER" &&
                Identifier(request.ApproverId)) &&
        (action is "release" or "short-pay" or "credit-memo-request"
            ? request.Amount is decimal amount && Number(amount, 2) && (action == "release" || amount > 0)
            : request.Amount is null);

    public static string MinorUnits(decimal amount) => amount.ToString("F2", CultureInfo.InvariantCulture);
}
