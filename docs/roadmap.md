# Tn25 roadmap

Seven phases, each ending with something a real hotel can use. Each phase gets its own specs
in `specs/`.

| Phase | Name | Scope |
| --- | --- | --- |
| 0 | Foundations | Spec Kit and constitution; Django skeleton (server and counter modes); Pi `setup.sh` and Windows `install.ps1` skeletons; GitHub Actions suite; SBOM and security scans |
| 1 | Counter billing | One counter, cash, offline. Menu and categories with sold-out switch; GST settings and GSTIN; tables, general pool, parcel; kitchen tickets (printer or none); thermal bill printing and reprint; cancel and credit note; shifts and cash close; sync to server; owner web login with today's sales; single-PC mode for hotels with one Windows PC and no server (milestone M7) |
| 2 | Stock, staff and costs | Raw materials and units; suppliers and purchases; optional recipes; stock counts; staff wages, attendance and advances; other expenses; UPI, card, split and credit payments |
| 3 | Analytics | Morning insight; week, month and year comparisons; raw material used vs bought; food and staff cost %; estimated profit |
| 4 | Predictions | Tamil calendar and festivals; demand forecasts; suggested purchase lists |
| 5 | Growth | Waiter phones over Wi-Fi; kitchen screen; local hub for multiple counters; multiple outlets; Tamil bills; owner MFA; WhatsApp and email; GST e-invoicing; Tally export |
| 6 | Native apps | Flutter Windows app with signed EXE (MSI for chains); Android app for counters and waiters |

## Multiple branches (phase 5)

A hotel with several branches is one business with one outlet per branch, on one central
server that every branch can reach (the cloud or the owner's own server online; not a home Pi
or single-PC mode). The menu is shared, and each branch can change prices and hide items. Each
branch has its own tables, printers, counters and bill series (for example `MDU-A`, `TRY-A`),
and a GSTIN of its own when it is in another state. A branch manager role runs one branch. The
owner sees each branch and all branches together. A one-branch hotel grows into this by moving
its data to the cloud (as in single-PC mode, phase 1 Story 9).

Already in place for it: Business → Outlet → Counter; bill series and number series per
counter; shifts and bills linked to their counter; every row scoped to its business with
row-level security. Still business-wide, to move under an outlet in phase 5 with a migration
that fills in the one existing outlet: areas and tables, GSTIN and bill header, price
overrides, and staff access. New phase 1 to 4 work should hang branch-specific data off the
outlet or counter, not the business.
