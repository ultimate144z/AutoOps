# R4 · IDoc-style goods movements

Reviewed 2026-12-30.

The public SAP documentation identifies movement code 101 as a goods receipt. The simulator accepts a small WMMBID02-style document based on Appendix D. It uses a control record, a posting-date header, and item records referring to PO lines. It accepts 101 for an accepted receipt, 122 for a return, and the synthetic code 901 for a separate rejection at intake. Its schema is deliberately smaller than an SAP IDoc. [SAP movement types](https://help.sap.com/docs/excise-tax-management/configuration/movement-types-and-categories-fields) · [AutoOps XML example](../../AUTOOPS_SPEC.md)

The .NET parser accepts UTF-8, prohibits DTDs, disables external resolution, bounds raw bytes, depth, and record counts, and rejects duplicate structural fields and repeated indistinguishable movements. A genuinely repeated receipt belongs in a separate document with its own number. A repeated document number and the same byte hash is a replay. Different bytes under that document number produce a conflict. [Microsoft XML reader settings](https://learn.microsoft.com/en-us/dotnet/api/system.xml.xmlreadersettings.dtdprocessing?view=net-10.0)
