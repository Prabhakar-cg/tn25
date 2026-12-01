# Tn25 roadmap

Eight phases, each ending with something a real hotel can use. Each phase gets its own specs
in `specs/`.

| Phase | Name | Scope |
| --- | --- | --- |
| 0 | Foundations | Spec Kit and constitution; Django skeleton (server and counter modes); Pi `setup.sh` and Windows `install.ps1` skeletons; GitHub Actions suite; SBOM and security scans |
| 1 | Counter billing | One counter, cash, offline. Menu and categories with sold-out switch; GST settings and GSTIN; tables, general pool, parcel; kitchen tickets (printer or none); thermal bill printing and reprint; cancel and credit note; shifts and cash close; sync to server; owner web login with today's sales; single-PC mode for hotels with one Windows PC and no server (milestone M7) |
| 2 | Stock, staff and costs | Raw materials and units; suppliers and purchases; optional recipes; stock counts; staff wages, attendance and advances; other expenses; UPI, card, split and credit payments |
| 3 | Managed cloud | Tn25 runs the central server in an Indian cloud region for small hotels: sign-up, plans and invoices, onboarding, monitoring, backups, support access only with the owner's consent. Hotels install only the counter, which stays offline-first and syncs to the cloud. Self-hosting (Pi, own server) stays available |
| 4 | Analytics | Morning insight; week, month and year comparisons; raw material used vs bought; food and staff cost %; estimated profit; analytics for each role (see below), computed on the server and pushed to counters and dashboards |
| 5 | Predictions | Tamil calendar and festivals; expected business (sales, covers, busy hours) and prep lists pushed to the counter and owner each morning; suggested purchase lists |
| 6 | Growth | Waiter phones over Wi-Fi; kitchen screen; local hub for multiple counters; multiple outlets; Tamil bills; owner MFA; WhatsApp and email; GST e-invoicing; Tally export |
| 7 | Native apps | Flutter Windows app with signed EXE (MSI for chains); Android app for counters and waiters |

## Multiple branches (phase 6)

A hotel with several branches is one business with one outlet per branch, on one central
server that every branch can reach (the cloud or the owner's own server online, or the managed cloud of phase 3; not a home Pi
or single-PC mode). The menu is shared, and each branch can change prices and hide items. Each
branch has its own tables, printers, counters and bill series (for example `MDU-A`, `TRY-A`),
and a GSTIN of its own when it is in another state. A branch manager role runs one branch. The
owner sees each branch and all branches together. A one-branch hotel grows into this by moving
its data to the cloud (as in single-PC mode, phase 1 Story 9).

Already in place for it: Business → Outlet → Counter; bill series and number series per
counter; shifts and bills linked to their counter; every row scoped to its business with
row-level security. Still business-wide, to move under an outlet in phase 6 with a migration
that fills in the one existing outlet: areas and tables, GSTIN and bill header, price
overrides, and staff access. New phase 1 to 5 work should hang branch-specific data off the
outlet or counter, not the business.

## Analytics for each role (phase 4)

Every role sees the numbers it can act on, and nothing more. All of it is computed on the
server from synced data; what a counter needs is pushed down with the menu, so it still shows
offline.

| Role | What they see |
| --- | --- |
| Cashier (counter) | Own shift so far: bills, cash expected, top items; items close to selling out; "busy from 7 PM" from the day's expected business |
| Kitchen (screen or printed list) | Morning prep list: expected quantities per dish for today, from predictions |
| Branch manager | Branch sales by day, hour and item; cancellations and discounts by approver; shift cash differences; staff hours; stock used vs expected and wastage |
| Owner | Morning insight across branches; comparisons with last week, month and year; food and staff cost %; estimated profit; expected business and suggested purchases |
| Accountant | GST summaries and exports (read-only), no operational figures |
| Tn25 team (managed cloud) | Service health and usage only. Business figures are never viewed without the owner's consent; any cross-hotel benchmark ("hotels like yours in Madurai") uses only anonymised, aggregated data and is opt-in |

## Managed cloud (phase 3)

Small hotels install only the counter; Tn25 runs the central server. The server is already
multi-tenant (business-scoped rows with PostgreSQL row-level security), so phase 3 adds what
running it for others needs: sign-up and plans, a Docker Compose deployment in an Indian
region, monitoring and alerts, point-in-time backups and restore drills, a support-access flow
that the owner approves, data export, and the policies a processor of business data needs under
India's DPDP Act. Analytics and predictions then run as nightly server jobs for every hotel and
push results (morning insight, expected business, prep lists) to dashboards and counters.
