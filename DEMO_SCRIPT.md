# SWARAJ DISHA — 3-minute demo

## Before you start (about 5 minutes)

1. Start the backend and frontend (see `README.md`). Use a private browser window at 1280 px or wider.
2. Reset the demo data. The script asks first and makes a backup:
   ```powershell
   .\.venv\Scripts\python.exe scripts\demo_reset.py
   ```
3. Open the app. If a shortlist shows at the bottom of the map, clear it with the bin icon.
4. Submit one partner claim, so there is something to approve at 2:25. Open
   `http://127.0.0.1:5173/partner-claim?facility_id=IND_003` and enter: GPU `B300`, count `256`, rate `4.80`,
   commitment `3-Year+ Reserved`, any contact name and email. Say in the demo that this claim is sample data.
5. Open these files once and keep them ready as fallbacks: a client PDF, a client Excel file, and screenshots of each step.

## The click path

| Time | Click | Say | If it fails |
| :--- | :--- | :--- | :--- |
| 0:00 | **War Room** → **Latency from: Mumbai** | "165 sites we can sell from. The rings are estimated fibre delay from Mumbai, not measurements." | No background map: pins and rings still work, so carry on. |
| 0:25 | **New Brief** → **Indian BFSI Sovereign Bank** | "One click turns a bank's request into hardware, a ranked list and reasons. ESDS is first because it is within 10 points of the best score and keeps data in India." | Use **Structured Architecture Form** in the same window. |
| 0:55 | **Load Top 4 into TCO Comparison**, then scroll to the sovereignty scorecard | "Every score shows its evidence and its gaps. It is indicative, not legal advice." | Open the client PDF you saved: page 3 has the scorecard. |
| 1:25 | **Dispatch Blind RFQ** → open a supplier link → enter a rate, commitment, weeks and uptime → **Submit** → return to the first tab, where the quote appears | "Suppliers never see the client's name or our benchmark. We see at once whether the price is fair." | Show the supplier page only, and describe the badge. |
| 2:00 | **ESDS Brokerage Desk (Internal)** | "This is what ESDS earns. Clients never see this screen." | Skip it; do not improvise figures. |
| 2:25 | **Client View** → export the proposal PDF. Then **Partner Ops** → **Approve & Go Live** | "The client file hides partner names. Approving a partner adds live supply to the map." | Open the saved PDF. |
| 2:50 | **Demand Radar** | "Demand against supply shows where ESDS should invest next." | Press **Try again**. |

## Do not say

- That the ESDS prices are real. They are made up and marked SAMPLE until ESDS uploads its own rate card.
- That the invoices are real tax invoices, or that the sales and accounts software is connected. Both are samples until ESDS supplies its details.
- That the GPU Health readings or sample pilot results come from real machines. They are made up and marked SAMPLE.
- That market prices update by themselves. A person approves each change, and prices are public list prices, not offers.
- That latency is measured, or that a compliance tag is a certificate.
- That the regulatory wording is approved. It shows "Awaiting ESDS approval" until a named person at ESDS approves it.
- That the INR figures are a forward rate. They use a planning assumption, printed on every export.

## After the demo

Run the reset again. Earlier data stays in `backend\backups\`. Supplier links from before the reset stop working.
