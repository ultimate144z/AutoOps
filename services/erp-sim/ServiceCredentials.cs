using System.Security.Claims;
using System.Security.Cryptography;
using System.Text.Encodings.Web;
using Microsoft.AspNetCore.Authentication;
using Microsoft.Extensions.Options;

namespace ErpSim;

internal sealed class ServiceCredentials(IConfiguration configuration)
{
    public const string Scheme = "ErpService";
    public const string Read = "erp.read";
    public const string Ingest = "erp.ingest";
    public const string Execute = "erp.execute";

    private readonly Dictionary<string, byte[]> tokens = new(StringComparer.Ordinal)
    {
        [Read] = DecodeConfigured(configuration["Erp:ReadToken"], "ReadToken"),
        [Ingest] = DecodeConfigured(configuration["Erp:IngestToken"], "IngestToken"),
        [Execute] = DecodeConfigured(configuration["Erp:ExecuteToken"], "ExecuteToken"),
    };

    public void EnsureDistinct()
    {
        if (tokens.Values.Select(Convert.ToHexString).Distinct(StringComparer.Ordinal).Count() != tokens.Count)
            throw new InvalidOperationException("Each ERP scope needs a separate service credential.");
    }

    public string? Scope(string value)
    {
        if (!ContractValidation.Key(value))
            return null;
        var token = Convert.FromHexString(value);
        string? scope = null;
        foreach (var (candidate, expected) in tokens)
        {
            if (CryptographicOperations.FixedTimeEquals(token, expected))
                scope = candidate;
        }
        return scope;
    }

    private static byte[] DecodeConfigured(string? value, string setting) =>
        ContractValidation.Key(value)
            ? Convert.FromHexString(value!)
            : throw new InvalidOperationException($"Erp:{setting} must be a 32-byte lowercase hex credential.");
}

internal sealed class ServiceAuthenticationHandler(
    IOptionsMonitor<AuthenticationSchemeOptions> options, ILoggerFactory logger,
    UrlEncoder encoder, ServiceCredentials credentials)
    : AuthenticationHandler<AuthenticationSchemeOptions>(options, logger, encoder)
{
    protected override Task<AuthenticateResult> HandleAuthenticateAsync()
    {
        var values = Request.Headers.Authorization;
        if (values.Count != 1 || values[0] is not string value ||
            !value.StartsWith("Bearer ", StringComparison.OrdinalIgnoreCase))
            return Task.FromResult(AuthenticateResult.NoResult());
        var scope = credentials.Scope(value["Bearer ".Length..]);
        if (scope is null)
            return Task.FromResult(AuthenticateResult.Fail("Invalid service credential."));

        var identity = new ClaimsIdentity([new Claim("erp_scope", scope)], Scheme.Name);
        return Task.FromResult(AuthenticateResult.Success(
            new AuthenticationTicket(new ClaimsPrincipal(identity), Scheme.Name)));
    }
}
