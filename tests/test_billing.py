"""Bills on a project (kohal, 2026-12-20): raised by the admin or the accountant, settled in parts by receipts only the admin records."""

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
