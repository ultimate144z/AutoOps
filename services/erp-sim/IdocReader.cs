using System.Globalization;
using System.Text;
using System.Xml;
using System.Xml.Linq;

namespace ErpSim;

internal static class IdocReader
{
    public const int MaximumBytes = 64 * 1024;
    private const int MaximumDepth = 6;
    private const int MaximumItems = 500;
    private static readonly UTF8Encoding Utf8 = new(encoderShouldEmitUTF8Identifier: false, throwOnInvalidBytes: true);

    public static ReceiptDocument Read(byte[] bytes)
    {
        if (bytes.Length is 0 or > MaximumBytes)
            throw new InvalidDataException("Goods receipt document exceeds the supported size.");

        var xml = Utf8.GetString(bytes);
        if (xml.StartsWith('\uFEFF'))
            xml = xml[1..];
        var settings = new XmlReaderSettings
        {
            DtdProcessing = DtdProcessing.Prohibit,
            XmlResolver = null,
            MaxCharactersInDocument = MaximumBytes,
            MaxCharactersFromEntities = 256,
            IgnoreComments = true,
            IgnoreProcessingInstructions = false,
            IgnoreWhitespace = true,
        };

        using (var reader = XmlReader.Create(new StringReader(xml), settings))
        {
            while (reader.Read())
            {
                if (reader.Depth > MaximumDepth || reader.NodeType == XmlNodeType.ProcessingInstruction)
                    throw new InvalidDataException("Goods receipt document has an unsupported XML structure.");
            }
        }

        using var checkedReader = XmlReader.Create(new StringReader(xml), settings);
        var document = XDocument.Load(checkedReader);
        if (document.Declaration?.Encoding is string declaration &&
            !declaration.Equals("UTF-8", StringComparison.OrdinalIgnoreCase))
            throw new InvalidDataException("Goods receipts must declare UTF-8.");

        var root = document.Root;
        if (root?.Name != "WMMBID02")
            throw new InvalidDataException("Unexpected goods receipt root.");
        RequireBody(root, [], ["IDOC"]);
        var idoc = One(root, "IDOC");
        RequireBody(idoc, ["BEGIN"], ["EDI_DC40", "E1MBXYH", "E1MBXYI"]);
        if ((string?)idoc.Attribute("BEGIN") != "1")
            throw new InvalidDataException("Missing IDoc begin marker.");

        var control = One(idoc, "EDI_DC40");
        RequireSegment(control, ["DOCNUM", "IDOCTYP", "MESTYP", "CREDAT", "CRETIM"]);
        var number = RequiredValue(control, "DOCNUM", 64);
        if (!ContractValidation.Identifier(number) ||
            RequiredValue(control, "IDOCTYP", 8) != "WMMBID02" ||
            RequiredValue(control, "MESTYP", 8) != "WMMBXY")
            throw new InvalidDataException("Unexpected IDoc control record.");
        var creationDate = OptionalValue(control, "CREDAT", 8);
        if (creationDate is not null)
            ParseDate(creationDate);
        var creationTime = OptionalValue(control, "CRETIM", 6);
        if (creationTime is not null &&
            !TimeOnly.TryParseExact(creationTime, "HHmmss", CultureInfo.InvariantCulture, DateTimeStyles.None, out _))
            throw new InvalidDataException("Invalid control record time.");

        var header = One(idoc, "E1MBXYH");
        RequireSegment(header, ["BLDAT", "BUDAT", "XBLNR"]);
        var documentDate = OptionalValue(header, "BLDAT", 8);
        if (documentDate is not null)
            ParseDate(documentDate);
        OptionalValue(header, "XBLNR", 64);
        var postingDate = ParseDate(RequiredValue(header, "BUDAT", 8));
        var items = idoc.Elements("E1MBXYI").Take(MaximumItems + 1).Select(ReadItem).ToArray();
        if (items.Length is 0 or > MaximumItems)
            throw new InvalidDataException("Invalid number of goods receipt items.");
        var distinctMovements = items.Select(item =>
            (item.PurchaseOrderId, item.PurchaseOrderLineId, item.ItemId, item.Movement, item.Quantity, item.Unit));
        if (distinctMovements.Distinct().Count() != items.Length)
            throw new InvalidDataException("Duplicate goods movement in one receipt document.");
        return new ReceiptDocument(number, postingDate, items);
    }

    private static ReceiptItem ReadItem(XElement element)
    {
        RequireSegment(element, ["MATNR", "BWART", "MENGE", "MEINS", "EBELN", "EBELP", "SGTXT"]);
        var item = RequiredValue(element, "MATNR", 64);
        var purchaseOrder = RequiredValue(element, "EBELN", 64);
        var line = RequiredValue(element, "EBELP", 64);
        var unit = RequiredValue(element, "MEINS", 8);
        var quantityText = RequiredValue(element, "MENGE", 20);
        if (!ContractValidation.Identifier(item) || !ContractValidation.Identifier(purchaseOrder) ||
            !ContractValidation.Identifier(line) || !ContractValidation.Unit(unit) ||
            !decimal.TryParse(quantityText, NumberStyles.AllowDecimalPoint, CultureInfo.InvariantCulture, out var quantity) ||
            !ContractValidation.Positive(quantity))
            throw new InvalidDataException("Invalid goods receipt item.");
        var movement = RequiredValue(element, "BWART", 3) switch
        {
            "101" => "RECEIPT",
            "122" => "RETURN",
            "901" => "REJECTION",
            _ => throw new InvalidDataException("Unsupported goods movement."),
        };
        return new ReceiptItem(purchaseOrder, line, item, movement, quantity, unit, OptionalValue(element, "SGTXT", 500));
    }

    private static DateOnly ParseDate(string text) =>
        DateOnly.TryParseExact(text, "yyyyMMdd", CultureInfo.InvariantCulture, DateTimeStyles.None, out var result) &&
            result != default
            ? result : throw new InvalidDataException("Invalid goods receipt date.");

    private static XElement One(XElement parent, string name)
    {
        var items = parent.Elements(name).Take(2).ToArray();
        return items.Length == 1 ? items[0] : throw new InvalidDataException("Expected one IDoc segment.");
    }

    private static string RequiredValue(XElement parent, string name, int limit) =>
        OptionalValue(parent, name, limit) is { Length: > 0 } value
            ? value : throw new InvalidDataException("A required IDoc field is missing.");

    private static string? OptionalValue(XElement parent, string name, int limit)
    {
        var items = parent.Elements(name).Take(2).ToArray();
        if (items.Length == 0)
            return null;
        var element = items[0];
        if (items.Length != 1 || element.HasAttributes || element.HasElements || element.Value.Length > limit)
            throw new InvalidDataException("A goods receipt field is duplicated or invalid.");
        return element.Value.Trim();
    }

    private static void RequireSegment(XElement element, string[] children)
    {
        RequireBody(element, ["SEGMENT"], children);
        if ((string?)element.Attribute("SEGMENT") != "1")
            throw new InvalidDataException("Missing IDoc segment marker.");
    }

    private static void RequireBody(XElement element, string[] attributes, string[] children)
    {
        if (element.Attributes().Any(attribute =>
                attribute.Name.Namespace != XNamespace.None || !attributes.Contains(attribute.Name.LocalName)) ||
            element.Elements().Any(child =>
                child.Name.Namespace != XNamespace.None || !children.Contains(child.Name.LocalName)) ||
            element.Nodes().OfType<XText>().Any(text => !string.IsNullOrWhiteSpace(text.Value)))
            throw new InvalidDataException("A goods receipt contains unexpected fields.");
    }
}
