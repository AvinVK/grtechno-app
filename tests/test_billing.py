"""Bills on a project (kohal, 2026-12-20): raised by the admin or the accountant, settled in parts by receipts only the admin records."""

import io

import pytest
from test_projects import make_project


def _bill(client, pid, **over):
    body = {"bill_no": "RA-01", "bill_date": "2026-12-10", "bill_type": "ra", "po_no": "PO/77", "po_date": "2026-11-01",
            "party_name": "Test Client", "address": "1 Main Road", "gst_no": "27ABCDE1234F1Z5", "particulars": "Fire alarm panel work",
            "uom": "Nos", "qty": "2", "amount": "100000", "gst_percent": "18", **over}
    return client.post(f"/api/projects/{pid}/bills", json=body)


def _receive(client, pid, bill_id, **over):
    body = {"base_percent": "50", "tds_percent": "10", "payment_account": "GR BB", "mode": "NEFT / RTGS", "paid_date": "2026-12-15", **over}
    return client.post(f"/api/projects/{pid}/bills/{bill_id}/payments", json=body)


def _bills(client, pid):
    return client.get(f"/api/projects/{pid}/bills").get_json()


def test_a_bill_works_out_its_gst_and_total_and_starts_open(client, admin_client):
    pid = make_project(client, admin_client)
    res = _bill(admin_client, pid)
    assert res.status_code == 201, res.get_json()
    bill = res.get_json()["bills"][0]
    assert (bill["gst_amount"], bill["total_amount"], bill["type_label"]) == (18000, 118000, "RA bill")
    assert (bill["status"], bill["remaining"], bill["received"], bill["payments"]) == ("open", 118000, 0, [])
    assert res.get_json()["totals"] == {"billed": 118000, "received": 0, "remaining": 118000}


def test_the_form_offers_the_clients_name_and_address_and_the_last_gst_number(client, admin_client):
    pid = make_project(client, admin_client)
    offered = _bills(admin_client, pid)
    assert offered["client"]["party_name"] and offered["client"]["gst_no"] == ""
    assert [t["value"] for t in offered["bill_types"]] == ["ra", "final"] and "GR BB" in offered["accounts"]
    _bill(admin_client, pid)
    assert _bills(admin_client, pid)["client"]["gst_no"] == "27ABCDE1234F1Z5"


def test_a_bill_needs_its_details_and_a_new_number(client, admin_client):
    pid = make_project(client, admin_client)
    assert _bill(admin_client, pid).status_code == 201
    assert "bill with that number" in _bill(admin_client, pid, bill_no="ra-01").get_json()["fields"]["bill_no"]
    fields = admin_client.post(f"/api/projects/{pid}/bills", json={}).get_json()["fields"]
    assert {"bill_no", "bill_date", "bill_type", "party_name", "particulars", "uom", "qty", "amount"} <= set(fields)
    for bad in ({"amount": "0"}, {"qty": "0"}, {"gst_percent": "101"}, {"gst_no": "123"}, {"bill_type": "other"}):
        assert _bill(admin_client, pid, bill_no="X", **bad).status_code == 422, bad
    assert len(_bills(admin_client, pid)["bills"]) == 1


def test_the_admin_and_the_accountant_see_and_raise_bills_nobody_else_does(client, admin_client, accounts_client, manager_client):
    pid = make_project(client, admin_client)
    assert _bill(accounts_client, pid).status_code == 201
    assert len(_bills(accounts_client, pid)["bills"]) == 1 and _bills(accounts_client, pid)["can_record"] is False
    assert _bills(admin_client, pid)["can_record"] is True
    for other in (client, manager_client):
        assert other.get(f"/api/projects/{pid}/bills").status_code in (403, 404)
        assert _bill(other, pid, bill_no="Z").status_code in (403, 404)


def test_a_receipt_takes_off_its_tds_settles_part_of_the_bill_and_counts_as_money_in(client, admin_client):
    pid = make_project(client, admin_client)
    bill_id = _bill(admin_client, pid).get_json()["bills"][0]["id"]
    res = _receive(admin_client, pid, bill_id)
    assert res.status_code == 201, res.get_json()
    bill = res.get_json()["bills"][0]
    paid = bill["payments"][0]
    # half of 1,00,000 is 50,000; 18% GST on it 9,000; the client holds back 10% TDS of the 50,000, so 54,000 reaches the bank
    assert (paid["base_amount"], paid["gst_amount"], paid["tds_amount"], paid["amount_received"]) == (50000, 9000, 5000, 54000)
    assert (bill["status"], bill["received"], bill["tds_total"], bill["remaining"]) == ("part", 54000, 5000, 59000)
    credits = [r for r in admin_client.get("/api/accounts/detail", query_string={"name": "GR BB"}).get_json()["entries"] if r["reason"] == "Bill payment"]
    assert len(credits) == 1 and (credits[0]["kind"], credits[0]["amount"], credits[0]["party"]) == ("credit", 54000, _bills(admin_client, pid)["client"]["party_name"]) and "RA bill RA-01" in credits[0]["detail"]


def test_the_rest_of_a_bill_closes_it_and_nothing_more_can_be_received(client, admin_client):
    pid = make_project(client, admin_client)
    bill_id = _bill(admin_client, pid).get_json()["bills"][0]["id"]
    assert _receive(admin_client, pid, bill_id).status_code == 201
    too_much = _receive(admin_client, pid, bill_id, base_percent="60")
    assert too_much.status_code == 422 and "more than what is left" in too_much.get_json()["fields"]["base_percent"]
    done = _receive(admin_client, pid, bill_id, base_percent="50", tds_percent="0", paid_date="2026-12-16").get_json()["bills"][0]
    assert (done["status"], done["remaining"], done["received"], done["base_left"]) == ("paid", 0, 54000 + 59000, 0)
    again = _receive(admin_client, pid, bill_id, base_percent="1")
    assert again.status_code == 422 and "fully paid" in again.get_json()["fields"]["base_percent"]


def test_a_receipt_is_checked_and_only_the_admin_records_one(client, admin_client, accounts_client):
    pid = make_project(client, admin_client)
    bill_id = _bill(admin_client, pid).get_json()["bills"][0]["id"]
    assert _receive(accounts_client, pid, bill_id).status_code == 403
    for bad in ({"base_percent": ""}, {"base_percent": "0"}, {"tds_percent": "101"}, {"payment_account": "Nowhere"}, {"mode": "Barter"},
                {"paid_date": "2999-01-01"}, {"paid_date": ""}):
        assert _receive(admin_client, pid, bill_id, **bad).status_code == 422, bad
    assert _bills(admin_client, pid)["bills"][0]["payments"] == []
    assert _receive(admin_client, pid, 99999).status_code == 404


def test_a_percentage_a_few_paise_short_of_all_that_is_left_still_closes_the_bill(client, admin_client):
    pid = make_project(client, admin_client)
    bill_id = _bill(admin_client, pid, amount="1000.01", gst_percent="0").get_json()["bills"][0]["id"]
    assert _receive(admin_client, pid, bill_id, base_percent="33.333", tds_percent="0").status_code == 201
    done = _receive(admin_client, pid, bill_id, base_percent="66.667", tds_percent="0").get_json()["bills"][0]
    assert (done["status"], done["remaining"], done["base_left"]) == ("paid", 0, 0)


@pytest.fixture
def _own_upload_dir(app, tmp_path):
    app.config["UPLOAD_DIR"] = tmp_path
    return tmp_path


def _file(client, pid, bill_id, content=b"%PDF-1.4 bill", name="bill.pdf", mime="application/pdf"):
    return client.post(f"/api/projects/{pid}/bills/{bill_id}/file", data={"bill": (io.BytesIO(content), name, mime)}, content_type="multipart/form-data")


def test_a_bill_can_carry_its_file_which_can_be_replaced_and_removed(client, admin_client, accounts_client, manager_client, _own_upload_dir):
    pid = make_project(client, admin_client)
    added = _bill(admin_client, pid).get_json()
    bill_id = added["added_id"]
    assert added["bills"][0]["file_url"] is None

    first = _file(admin_client, pid, bill_id)
    assert first.status_code == 201, first.get_json()
    url = first.get_json()["bill"]["file_url"]
    assert url.startswith("/uploads/project_bills/") and url.endswith(".pdf")
    assert admin_client.get(url).data == b"%PDF-1.4 bill"
    assert _bills(admin_client, pid)["bills"][0]["file_url"] == url

    second = _file(accounts_client, pid, bill_id, b"\x89PNG...", "scan.png", "image/png").get_json()["bill"]["file_url"]       # the accountant may too
    assert second != url and second.endswith(".png")
    assert not (_own_upload_dir / "project_bills" / url.rsplit("/", 1)[1]).exists()            # the replaced file is gone

    assert _file(admin_client, pid, bill_id, b"x", "a.exe", "application/x-msdownload").status_code == 422
    assert admin_client.post(f"/api/projects/{pid}/bills/{bill_id}/file", data={}, content_type="multipart/form-data").status_code == 422
    assert _file(manager_client, pid, bill_id).status_code in (403, 404)
    assert _file(admin_client, pid, bill_id + 99).status_code == 404

    assert admin_client.delete(f"/api/projects/{pid}/bills/{bill_id}/file").get_json()["bill"]["file_url"] is None
    assert list((_own_upload_dir / "project_bills").iterdir()) == []


def test_the_bills_report_shows_billed_received_and_left_for_each_project_as_at_the_month_end(client, admin_client, manager_client):
    openpyxl = pytest.importorskip("openpyxl")
    pid = make_project(client, admin_client)
    first = _bill(admin_client, pid, bill_no="RA-01", bill_date="2026-11-10").get_json()["added_id"]          # 1,18,000
    _bill(admin_client, pid, bill_no="FIN-01", bill_type="final", bill_date="2026-12-05", amount="50000")      # 59,000
    assert _receive(admin_client, pid, first, base_percent="50", tds_percent="10", paid_date="2026-11-20").status_code == 201     # 54,000 net
    assert _receive(admin_client, pid, first, base_percent="25", tds_percent="0", paid_date="2026-12-08").status_code == 201       # 29,500 net

    def book(month):
        res = admin_client.get("/api/reports/bills", query_string={"month": month})
        assert res.status_code == 200, res.data
        wb = openpyxl.load_workbook(io.BytesIO(res.data), data_only=True)
        return wb, {name: [list(r) for r in wb[name].iter_rows(values_only=True)] for name in wb.sheetnames}

    wb, sheets = book("2026-12")
    assert wb.sheetnames == ["Summary", "Bills", "Receipts"]
    project = next(r for r in sheets["Summary"] if r[0] and str(r[0]).startswith("PRJ-"))
    # 3 columns of who, then bills raised, billed, received, TDS, left, billed in the month, received in the month
    assert project[3:10] == [2, 177000.0, 83500.0, 5000.0, 59000.0 + 29500.0, 59000.0, 29500.0]
    assert sheets["Summary"][-1][4:8] == [177000.0, 83500.0, 5000.0, 88500.0]
    bills = {r[2]: r for r in sheets["Bills"][1:]}
    assert (bills["RA-01"][3], bills["RA-01"][16], bills["RA-01"][17], bills["RA-01"][19], bills["RA-01"][20]) == ("RA bill", 118000.0, 83500.0, 29500.0, "Part paid")
    assert (bills["FIN-01"][3], bills["FIN-01"][19], bills["FIN-01"][20], bills["FIN-01"][22]) == ("Final bill", 59000.0, "Open", "No")
    assert [(r[2], r[9], r[10]) for r in sheets["Receipts"][1:]] == [("RA-01", 29500.0, "GR BB")]                  # only December's receipt

    _, earlier = book("2026-11")                                  # as it stood at the end of November: FIN-01 not raised yet, 25% not received yet
    assert [r[2] for r in earlier["Bills"][1:]] == ["RA-01"]
    assert earlier["Bills"][1][17:21] == [54000.0, 5000.0, 59000.0, "Part paid"][:2] + [59000.0, "Part paid"]          # received, TDS, left, status
    assert admin_client.get("/api/reports/bills/view", query_string={"month": "2026-12"}).status_code == 200
    assert manager_client.get("/api/reports/bills").status_code == 403


def _credits(client, account="GR BB"):
    entries = client.get("/api/accounts/detail", query_string={"name": account}).get_json()["entries"]
    return [(e["amount"], e["date"] if "date" in e else None) for e in entries if e["reason"] == "Bill payment"]


def test_a_bill_can_be_corrected_and_its_money_follows_until_a_payment_is_recorded(client, admin_client, accounts_client, manager_client):
    pid = make_project(client, admin_client)
    bill_id = _bill(admin_client, pid).get_json()["added_id"]
    _bill(admin_client, pid, bill_no="RA-02")

    def body(**over):
        return {"bill_no": "RA-01", "bill_date": "2026-12-10", "bill_type": "ra", "po_no": "PO/77", "po_date": "2026-11-01", "party_name": "Test Client",
                "address": "1 Main Road", "gst_no": "27ABCDE1234F1Z5", "particulars": "Fire alarm panel work", "uom": "Nos", "qty": "2",
                "amount": "100000", "gst_percent": "18", **over}

    def edit(client, **over):
        return client.patch(f"/api/projects/{pid}/bills/{bill_id}", json=body(**over))

    res = edit(accounts_client, amount="200000", gst_percent="12", bill_type="final", particulars="Panel and cabling", po_no="")        # the accountant may
    assert res.status_code == 200, res.get_json()
    bill = next(b for b in res.get_json()["bills"] if b["id"] == bill_id)
    assert (bill["amount"], bill["gst_amount"], bill["total_amount"], bill["type_label"], bill["particulars"], bill["po_no"]) == (200000, 24000, 224000, "Final bill", "Panel and cabling", "")
    assert bill["remaining"] == 224000 and res.get_json()["totals"]["billed"] == 224000 + 118000

    assert "bill with that number" in edit(admin_client, bill_no="ra-02").get_json()["fields"]["bill_no"]                      # another bill's number
    assert edit(admin_client).status_code == 200 and edit(admin_client, bill_no="RA-01").status_code == 200                         # its own number is fine
    assert edit(admin_client, amount="0").status_code == 422
    assert edit(manager_client).status_code in (403, 404) and edit(client).status_code in (403, 404)
    assert admin_client.patch(f"/api/projects/{pid}/bills/{bill_id + 99}", json=body()).status_code == 404

    assert _receive(admin_client, pid, bill_id, base_percent="50", tds_percent="0").status_code == 201
    # money is in: the bill is fixed - no edit, no delete (kohal, 2026-12-22)
    res = edit(admin_client, particulars="Corrected words")
    assert res.status_code == 409 and "once a payment has been received" in res.get_json()["error"]
    assert admin_client.delete(f"/api/projects/{pid}/bills/{bill_id}").status_code == 409
    after = next(b for b in _bills(admin_client, pid)["bills"] if b["id"] == bill_id)
    assert (after["particulars"], after["amount"], len(after["payments"])) == ("Fire alarm panel work", 100000, 1)


def test_a_bill_with_no_payment_can_be_deleted_with_its_file_by_the_admin_or_accountant(client, admin_client, accounts_client, manager_client, _own_upload_dir):
    pid = make_project(client, admin_client)
    first = _bill(admin_client, pid).get_json()["added_id"]
    second = _bill(admin_client, pid, bill_no="RA-02").get_json()["added_id"]
    url = lambda bid: f"/api/projects/{pid}/bills/{bid}"
    assert manager_client.delete(url(first)).status_code in (403, 404) and client.delete(url(first)).status_code in (403, 404)
    res = accounts_client.delete(url(first))                                             # the accountant may, as they raise bills
    assert res.status_code == 200 and [b["id"] for b in res.get_json()["bills"]] == [second]
    assert admin_client.delete(url(first)).status_code == 404                              # already gone
    assert admin_client.delete(url(second + 99)).status_code == 404
    assert _receive(admin_client, pid, second, base_percent="10", tds_percent="0").status_code == 201
    assert admin_client.delete(url(second)).status_code == 409                            # paid against: stays
    assert [b["id"] for b in _bills(admin_client, pid)["bills"]] == [second]


def test_a_payment_received_can_be_corrected_by_the_admin_and_accounts_follows(client, admin_client, accounts_client):
    pid = make_project(client, admin_client)
    bill_id = _bill(admin_client, pid).get_json()["added_id"]                                    # 1,00,000 + 18% = 1,18,000
    _receive(admin_client, pid, bill_id, base_percent="50", tds_percent="10")                    # 50,000 + 9,000 - 5,000 = 54,000
    _receive(admin_client, pid, bill_id, base_percent="30", tds_percent="0", paid_date="2026-12-16")
    first, second = [p["id"] for p in _bills(admin_client, pid)["bills"][0]["payments"]]
    assert sorted(a for a, _ in _credits(admin_client)) == [35400.0, 54000.0]

    def correct(client, payment, **over):
        body = {"base_percent": "50", "tds_percent": "10", "payment_account": "GR BB", "mode": "NEFT / RTGS", "paid_date": "2026-12-15", **over}
        return client.patch(f"/api/projects/{pid}/bills/{bill_id}/payments/{payment}", json=body)

    res = correct(admin_client, first, base_percent="60", tds_percent="2", payment_account="GR CANARA BANK", mode="Cheque", paid_date="2026-12-12")
    assert res.status_code == 200, res.get_json()
    bill = res.get_json()["bills"][0]
    changed = next(p for p in bill["payments"] if p["id"] == first)
    assert (changed["base_amount"], changed["gst_amount"], changed["tds_amount"], changed["amount_received"]) == (60000, 10800, 1200, 69600)
    assert (changed["payment_account"], changed["mode"], changed["paid_date"], changed["recorded_by"] is not None) == ("GR CANARA BANK", "Cheque", "2026-12-12", True)
    assert (bill["received"], bill["remaining"], bill["status"]) == (69600 + 35400, 118000 - (60000 + 10800) - (30000 + 5400), "part")      # left = 11,800 -> 10% of the bill
    assert [a for a, _ in _credits(admin_client, "GR CANARA BANK")] == [69600.0] and [a for a, _ in _credits(admin_client)] == [35400.0]          # the money moved account

    assert correct(admin_client, first, base_percent="75").status_code == 422                      # 75 + 30 is more than the whole bill
    assert correct(admin_client, first, base_percent="70").status_code == 200                      # exactly the rest: the bill closes
    assert _bills(admin_client, pid)["bills"][0]["status"] == "paid"
    assert correct(admin_client, first, paid_date="2999-01-01").status_code == 422
    assert correct(admin_client, first, mode="Barter").status_code == 422
    assert correct(accounts_client, first).status_code == 403                                      # only the admin
    assert correct(admin_client, second + 99).status_code == 404
    assert correct(admin_client, first, base_percent="40").status_code == 200 and _bills(admin_client, pid)["bills"][0]["status"] == "part"          # and it can reopen


def test_a_clients_gst_number_is_kept_on_the_client_shown_on_their_projects_and_offered_on_a_bill(client, admin_client):
    pid = make_project(client, admin_client)
    detail = admin_client.get(f"/api/projects/{pid}").get_json()
    cid = detail["client"]["id"]
    assert detail["client"]["gst_no"] == "" and _bills(admin_client, pid)["client"]["gst_no"] == ""

    assert admin_client.patch(f"/api/clients/{cid}", json={"name": "Test Client", "gst_no": "27abcde 1234f1z5"}).status_code == 200      # tidied up: capitals, no spaces
    assert admin_client.get(f"/api/clients/{cid}").get_json()["client"]["gst_no"] == "27ABCDE1234F1Z5"
    assert admin_client.get(f"/api/projects/{pid}").get_json()["client"]["gst_no"] == "27ABCDE1234F1Z5"         # the project's More details tab
    assert _bills(admin_client, pid)["client"]["gst_no"] == "27ABCDE1234F1Z5"                                    # offered on the bill form

    bad = admin_client.patch(f"/api/clients/{cid}", json={"name": "Test Client", "gst_no": "123"})
    assert bad.status_code == 422 and "15 letters and digits" in bad.get_json()["fields"]["gst_no"]
    assert admin_client.patch(f"/api/clients/{cid}", json={"name": "Test Client", "gst_no": ""}).status_code == 200      # and it can be cleared
    assert admin_client.get(f"/api/clients/{cid}").get_json()["client"]["gst_no"] == ""

    made = admin_client.post("/api/clients", json={"name": "Brand New Client", "gst_no": "29AAAAA0000A1Z5"})
    assert made.status_code == 201 and made.get_json()["client"]["gst_no"] == "29AAAAA0000A1Z5"


def test_a_credit_note_for_the_extra_received_is_only_for_a_bill_received_in_full(client, admin_client, accounts_client, manager_client, _own_upload_dir):
    pid = make_project(client, admin_client)
    bill_id = _bill(admin_client, pid).get_json()["added_id"]                                   # 1,18,000
    url = f"/api/projects/{pid}/bills/{bill_id}/credit-notes"

    def note(client, file=True, **over):
        data = {"credit_note_no": "CN-1", "credit_note_date": "2026-12-20", "amount": "2500", "payment_account": "GR BB", "mode": "NEFT / RTGS", **over}
        if file:
            data["credit_note_file"] = (io.BytesIO(b"%PDF-1.4 credit note"), "cn.pdf", "application/pdf")
        return client.post(url, data=data, content_type="multipart/form-data")

    refused = note(admin_client)                                                                 # nothing received yet
    assert refused.status_code == 409 and refused.get_json()["error"] == "Payment received is not more than the billed amount, so a credit note can't be uploaded."
    _receive(admin_client, pid, bill_id, base_percent="60", tds_percent="0")
    assert note(admin_client).status_code == 409                                                  # part received: still not more than billed
    _receive(admin_client, pid, bill_id, base_percent="40", tds_percent="0")                      # now in full

    assert note(accounts_client).status_code == 403 and note(manager_client).status_code in (403, 404)
    assert note(admin_client, credit_note_no="").status_code == 422
    assert note(admin_client, amount="0").status_code == 422 and note(admin_client, amount="").status_code == 422
    assert note(admin_client, credit_note_date="2999-01-01").status_code == 422 and note(admin_client, credit_note_date="").status_code == 422
    assert note(admin_client, payment_account="Nowhere").status_code == 422 and note(admin_client, mode="Barter").status_code == 422
    assert admin_client.post(url, data={"credit_note_no": "x", "credit_note_date": "2026-12-20", "amount": "1", "payment_account": "GR BB", "mode": "NEFT / RTGS",
                                        "credit_note_file": (io.BytesIO(b"x"), "a.exe", "application/x-msdownload")}, content_type="multipart/form-data").status_code == 422
    assert admin_client.post(url.replace(str(bill_id), str(bill_id + 99)), data={}, content_type="multipart/form-data").status_code == 404

    res = note(admin_client)
    assert res.status_code == 201, res.get_json()
    saved = res.get_json()["bills"][0]["credit_notes"]
    assert [(n["credit_note_no"], n["amount"], n["payment_account"], n["mode"], n["credit_note_date"]) for n in saved] == [("CN-1", 2500, "GR BB", "NEFT / RTGS", "2026-12-20")]
    assert admin_client.get(saved[0]["file_url"]).data == b"%PDF-1.4 credit note"
    assert note(admin_client, file=False, credit_note_no="CN-2", amount="100").status_code == 201          # the file is optional
    entries = admin_client.get("/api/accounts/detail", query_string={"name": "GR BB"}).get_json()["entries"]
    assert sorted(e["amount"] for e in entries if e["reason"] == "Credit note") == [100.0, 2500.0]            # the extra is money in
    # the payments the credit note rests on stay as they were
    corrected = admin_client.patch(f"/api/projects/{pid}/bills/{bill_id}/payments/{_bills(admin_client, pid)['bills'][0]['payments'][0]['id']}",
                                   json={"base_percent": "50", "tds_percent": "0", "payment_account": "GR BB", "mode": "NEFT / RTGS", "paid_date": "2026-12-15"})
    assert corrected.status_code == 409
