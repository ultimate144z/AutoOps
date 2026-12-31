using Microsoft.EntityFrameworkCore;

namespace ErpSim;

internal sealed class ErpDatabase(DbContextOptions<ErpDatabase> options) : DbContext(options)
{
    public DbSet<Ledger> Ledger => Set<Ledger>();
    public DbSet<OrderRow> Orders => Set<OrderRow>();
    public DbSet<InvoiceRow> Invoices => Set<InvoiceRow>();
    public DbSet<ReceiptRow> Receipts => Set<ReceiptRow>();
    public DbSet<ReceiptOrder> ReceiptOrders => Set<ReceiptOrder>();
    public DbSet<ActionRow> Actions => Set<ActionRow>();

    protected override void OnModelCreating(ModelBuilder model)
    {
        model.HasDefaultSchema("erp");
        model.Entity<Ledger>().ToTable("ledger").HasKey(row => row.Id);
        model.Entity<OrderRow>().ToTable("purchase_orders").HasKey(row => row.Id);
        model.Entity<InvoiceRow>().ToTable("invoices").HasKey(row => row.Id);
        model.Entity<ReceiptRow>().ToTable("goods_receipts").HasKey(row => row.Number);
        model.Entity<ReceiptOrder>().ToTable("receipt_orders").HasKey(row => new { row.OrderId, row.Number });
        model.Entity<ActionRow>().ToTable("actions").HasKey(row => row.Id);
        model.Entity<OrderRow>().Property(row => row.Document).HasColumnType("jsonb");
        model.Entity<InvoiceRow>().Property(row => row.Document).HasColumnType("jsonb");
        model.Entity<ReceiptRow>().Property(row => row.Document).HasColumnType("jsonb");
        model.Entity<ActionRow>().Property(row => row.Result).HasColumnType("jsonb");
        model.Entity<ReceiptOrder>().HasOne<ReceiptRow>().WithMany().HasForeignKey(row => row.Number);
        model.Entity<ReceiptOrder>().HasOne<OrderRow>().WithMany().HasForeignKey(row => row.OrderId);
        model.Entity<ActionRow>().HasOne<InvoiceRow>().WithMany().HasForeignKey(row => row.InvoiceId);
    }
}

internal sealed class Ledger
{
    public int Id { get; init; }
    public long Version { get; set; }
}

internal sealed record OrderRow(string Id, string VendorId, string Status, string Document);

internal sealed class InvoiceRow
{
    public required string Id { get; init; }
    public required string VendorId { get; init; }
    public required string InvoiceNumber { get; init; }
    public required string Document { get; init; }
    public required string Status { get; set; }
    public long Version { get; set; }
}

internal sealed record ReceiptRow(string Number, string ContentHash, string Document);
internal sealed record ReceiptOrder(string OrderId, string Number);
internal sealed record ActionRow(string Id, string InvoiceId, string Key, string RequestHash, string Result);
