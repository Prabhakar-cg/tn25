# Tn25 product decisions

Agreed with the project owner on 28 Nov 2026. The constitution (`.specify/memory/constitution.md`)
holds the binding rules; this file records the product choices behind them.

## Vision

A billing, stock, analytics and suggestions platform for stores, starting with hotels and
restaurants in Tamil Nadu. The owner at the counter issues bills quickly while seeing how much
raw material is left and how sales are going. The same product scales from a tea stall to a
multi-outlet chain.

## Decisions

| Area | Decision |
| --- | --- |
| Market | Tamil Nadu, India, with GST billing |
| First segment | Hotels and restaurants; retail later as a simpler case |
| Internet | Offline first; data syncs when online |
| Counter devices | Windows PC in phases 1–6 (local service + full-screen browser); native Windows and Android apps in phase 7 |
| Delivery | Multi-tenant cloud service in an Indian region, or the owner's own server. MVP runs on a Raspberry Pi |
| Seating and bill types | Table (dine-in), general pool (no table, e.g. outside seating for tea), parcel |
| Order taking | Cashier only in phase 1; waiter phones (browser over hotel Wi-Fi) in phase 6 |
| Kitchen tickets | Per hotel: kitchen printer, kitchen screen (later) or none |
| Payments | Phase 1 cash only; phase 2 adds UPI, card, split bills and credit (khata) |
| GST | Editable: rate per item, inclusive/exclusive, CGST/SGST or IGST, composition scheme, GSTIN on bill |
| Tips and service charge | Customer-optional, off by default (2022 consumer guidelines) |
| Bill language | English in phase 1; Tamil later (printed as an image on thermal printers) |
| Roles in phase 1 | Owner and cashier. Cancel, discount and old-bill reprint need the owner's PIN |
| Sold out | Per-item sold-out switch in phase 1 |
| Shifts | Several shifts per day; opening cash, note-wise count, expected vs counted with reason, printed shift report, bills locked after close |
| Printers | Generic: ESC/POS direct (USB, network; 58/80 mm; cutter, drawer, logo) or any Windows-driver printer. Bluetooth in phase 7 |
| Owner login | Email and password (django-allauth). MFA parked until phase 6 |

## Analytics: the morning insight (phase 4)

Shown on the owner's web dashboard each morning; no WhatsApp or email in early phases.

- Yesterday against the same day last week, month and year, festival-aware.
- Top sellers, slow movers, busy hours.
- Raw material the sold items should have used (recipes) against what was bought and is left.
- Low stock with days left and a suggested purchase list.
- Food cost %, staff cost %, estimated profit.

Inputs recorded in phase 2: purchases (supplier, item, quantity, unit, price), optional recipes
with stock counts as a fallback, staff (wage type daily/weekly/monthly, attendance, advances),
and other expenses (gas, electricity, rent).
