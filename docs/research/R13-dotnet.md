# R13 · .NET toolchain

Reviewed 2026-12-30.

.NET 10 is the active LTS line. The December servicing release pairs ASP.NET Core 10.0.16 with SDK 10.0.405. The project pins that SDK in `global.json`. A workspace-local Windows extraction passed the version check after its ZIP matched Microsoft's published SHA-512. [Microsoft support policy](https://dotnet.microsoft.com/en-us/platform/support/policy/dotnet-core) · [Microsoft SDK release](https://dotnet.microsoft.com/en-us/download/dotnet/10.0)

ASP.NET Core supports OpenAPI generation with its first-party package. Npgsql's EF Core 10 provider targets the .NET 10 stack and supports JSON columns. The ERP service will publish the OpenAPI document and verify its Python client against it. Check NuGet advisories, lock the restore, and test against the selected Postgres server before accepting this phase. [ASP.NET Core OpenAPI](https://learn.microsoft.com/en-us/aspnet/core/fundamentals/openapi/overview?view=aspnetcore-10.0) · [Npgsql EF Core release notes](https://www.npgsql.org/efcore/release-notes/10.0.html)
