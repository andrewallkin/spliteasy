"""Endpoint tests for receipt items, assignment, currency and deletion."""

import uuid
from decimal import Decimal

from db_helpers import get_assignments, get_items, seed_receipt

pytestmark = [
    __import__("pytest").mark.usefixtures("db"),
]


async def test_items_endpoint_returns_all_assignments(client, db_session, make_user, make_group):
    a, b, c = await make_user("A"), await make_user("B"), await make_user("C")
    group = await make_group("g", [a.user, b.user, c.user])
    receipt = await seed_receipt(db_session, group, a.user, [("Milk", "30.00"), ("Bread", "12.00")])

    # Milk fully to C; Bread equal among A and B.
    from app.models.line_item import ItemAssignment

    items = await get_items(db_session, receipt)
    milk, bread = items
    db_session.add(
        ItemAssignment(line_item_id=milk.id, user_id=c.id, share_type="full", share_amount=milk.amount)
    )
    equal_users = sorted([a.id, b.id], key=lambda v: str(v))
    per_person = Decimal("6.00")
    for index, uid in enumerate(equal_users):
        share = per_person if index < len(equal_users) - 1 else bread.amount - per_person * (
            len(equal_users) - 1
        )
        db_session.add(
            ItemAssignment(line_item_id=bread.id, user_id=uuid.UUID(uid), share_type="equal", share_amount=share)
        )
    receipt.status = "assigned"
    receipt.paid_by_user_id = a.user.id
    await db_session.commit()

    response = await client.get(f"/receipts/{receipt.id}/items", headers=a.headers)
    assert response.status_code == 200
    by_description = {item["description"]: item for item in response.json()}
    milk_out = by_description["Milk"]
    assert milk_out["assignee"] == c.id
    assert milk_out["assignments"] == [
        {"user_id": c.id, "share_type": "full", "share_amount": "30.00"}
    ]
    bread_out = by_description["Bread"]
    assert bread_out["assignee"] is None
    assert {assignment["user_id"] for assignment in bread_out["assignments"]} == {a.id, b.id}
    assert sum(Decimal(a["share_amount"]) for a in bread_out["assignments"]) == Decimal("12.00")


async def test_assign_payer_must_be_member(client, db_session, make_user, make_group):
    a, b = await make_user("A"), await make_user("B")
    group = await make_group("g", [a.user, b.user])
    stranger = await make_user("Stranger")
    receipt = await seed_receipt(
        db_session, group, a.user, [("Milk", "40.00")], status="confirmed", paid_by=a.user
    )

    async def assign(payer_id):
        return await client.post(
            f"/receipts/{receipt.id}/assign",
            json={
                "paid_by": payer_id,
                "assignments": [
                    {"line_item_id": str(item.id), "shares": [{"user_id": b.id, "share_type": "full"}]}
                    for item in await get_items(db_session, receipt)
                ],
            },
            headers=a.headers,
        )

    ok = await assign(a.id)
    assert ok.status_code == 200, ok.text

    # Reassign with a non-member payer: rejected, nothing changes.
    for payer_id in (stranger.id, str(uuid.uuid4())):
        response = await assign(payer_id)
        assert response.status_code == 400
        assert response.json()["detail"] == "paid_by must be a group member"
    assignments = await get_assignments(db_session, receipt)
    assert {str(a_.user_id) for a_ in assignments} == {b.id}
    assert (await client.get(f"/receipts/{receipt.id}", headers=a.headers)).json()["status"] == "assigned"


async def test_former_member_payer_rejected(client, db_session, make_user, make_group):
    a, b = await make_user("A"), await make_user("B")
    group = await make_group("g", [a.user, b.user])
    from sqlalchemy import select

    from app.models.group_member import GroupMember

    receipt = await seed_receipt(
        db_session, group, a.user, [("Milk", "40.00")], status="confirmed", paid_by=a.user
    )
    # B is a former member (removed).
    member = (
        await db_session.scalars(
            select(GroupMember).where(
                GroupMember.group_id == group.id, GroupMember.user_id == b.user.id
            )
        )
    ).one()
    await db_session.delete(member)
    await db_session.commit()

    response = await client.post(
        f"/receipts/{receipt.id}/assign",
        json={
            "paid_by": b.id,
            "assignments": [
                {"line_item_id": str(item.id), "shares": [{"user_id": a.id, "share_type": "full"}]}
                for item in await get_items(db_session, receipt)
            ],
        },
        headers=a.headers,
    )
    assert response.status_code == 400


async def test_foreign_currency_receipts_excluded_from_balances(
    client, db_session, make_user, make_group
):
    a, b = await make_user("A"), await make_user("B")
    group = await make_group("g", [a.user, b.user])
    receipt = await seed_receipt(
        db_session, group, a.user, [("Snacks", "100.00")], status="confirmed", currency="USD"
    )

    response = await client.post(
        f"/receipts/{receipt.id}/assign",
        json={
            "paid_by": a.id,
            "assignments": [
                {"line_item_id": str(item.id), "shares": [{"user_id": b.id, "share_type": "full"}]}
                for item in await get_items(db_session, receipt)
            ],
        },
        headers=a.headers,
    )
    assert response.status_code == 400
    assert "balances use ZAR" in response.json()["detail"]

    # Convert the receipt to rand (confirmed); assigning then includes it.
    patched = await client.patch(
        f"/receipts/{receipt.id}",
        json={"currency": "ZAR", "total_amount": "100.00"},
        params={"confirm_currency_conversion": True},
        headers=a.headers,
    )
    assert patched.status_code == 200
    assigned = await client.post(
        f"/receipts/{receipt.id}/assign",
        json={
            "paid_by": a.id,
            "assignments": [
                {"line_item_id": str(item.id), "shares": [{"user_id": b.id, "share_type": "full"}]}
                for item in await get_items(db_session, receipt)
            ],
        },
        headers=a.headers,
    )
    assert assigned.status_code == 200
    balances = (await client.get(f"/groups/{group.id}/balances", headers=a.headers)).json()
    by_user = {item["user_id"]: item["net_amount"] for item in balances["balances"]}
    assert by_user[a.id] == "100.00"
    assert by_user[b.id] == "-100.00"
    assert balances["excluded_receipts"] == []


async def test_legacy_zar_aliases_and_null_currency_count_as_zar(
    client, db_session, make_user, make_group
):
    a, b = await make_user("A"), await make_user("B")
    group = await make_group("g", [a.user, b.user])
    for currency in ("R", "rand", None):
        receipt = await seed_receipt(
            db_session, group, a.user, [("Item", "10.00")], status="confirmed", currency=currency
        )
        assigned = await client.post(
            f"/receipts/{receipt.id}/assign",
            json={
                "paid_by": a.id,
                "assignments": [
                    {"line_item_id": str(item.id), "shares": [{"user_id": b.id, "share_type": "full"}]}
                    for item in await get_items(db_session, receipt)
                ],
            },
            headers=a.headers,
        )
        assert assigned.status_code == 200, (currency, assigned.text)


async def test_excluded_receipts_listed_in_balances(client, db_session, make_user, make_group):
    a, b = await make_user("A"), await make_user("B")
    group = await make_group("g", [a.user, b.user])
    receipt = await seed_receipt(db_session, group, a.user, [("Snacks", "50.00")], currency="EUR")
    # Mark assigned without assignments via direct seeding.
    receipt.status = "assigned"
    receipt.paid_by_user_id = a.user.id
    await db_session.commit()

    balances = (await client.get(f"/groups/{group.id}/balances", headers=a.headers)).json()
    assert balances["excluded_receipts"] == [
        {
            "id": str(receipt.id),
            "nickname": "Test receipt",
            "merchant_name": None,
            "currency": "EUR",
            "total_amount": "50.00",
        }
    ]
    assert all(item["net_amount"] == "0.00" for item in balances["balances"])

    # Patching the currency to rand (confirmed) includes it again.
    patched = await client.patch(
        f"/receipts/{receipt.id}",
        json={"currency": "ZAR"},
        params={"confirm_currency_conversion": True},
        headers=a.headers,
    )
    assert patched.status_code == 200
    balances = (await client.get(f"/groups/{group.id}/balances", headers=a.headers)).json()
    assert balances["excluded_receipts"] == []


async def test_unrecognised_patch_currency_rejected(client, db_session, make_user, make_group):
    a = await make_user("A")
    group = await make_group("g", [a.user])
    receipt = await seed_receipt(db_session, group, a.user, [("Item", "10.00")])
    response = await client.patch(
        f"/receipts/{receipt.id}", json={"currency": "dollars"}, headers=a.headers
    )
    assert response.status_code == 400
    assert "Unsupported currency" in response.json()["detail"]


async def test_converting_foreign_receipt_to_zar_requires_confirmation(
    client, db_session, make_user, make_group
):
    a = await make_user("A")
    group = await make_group("g", [a.user])
    receipt = await seed_receipt(
        db_session, group, a.user, [("Item", "10.00")], currency="USD"
    )

    response = await client.patch(
        f"/receipts/{receipt.id}", json={"currency": "ZAR"}, headers=a.headers
    )
    assert response.status_code == 409
    detail = response.json()["detail"]
    assert detail["code"] == "currency_conversion_required"
    # Unchanged until confirmed.
    assert (await client.get(f"/receipts/{receipt.id}", headers=a.headers)).json()["currency"] == "USD"

    confirmed = await client.patch(
        f"/receipts/{receipt.id}",
        json={"currency": "ZAR"},
        params={"confirm_currency_conversion": True},
        headers=a.headers,
    )
    assert confirmed.status_code == 200
    assert confirmed.json()["currency"] == "ZAR"

    # ZAR → ZAR needs no confirmation; non-ZAR → non-ZAR doesn't either.
    second = await client.patch(
        f"/receipts/{receipt.id}", json={"currency": "USD"}, headers=a.headers
    )
    assert second.status_code == 200


async def test_convert_to_zar_then_assign_from_edit_flow(
    client, db_session, make_user, make_group
):
    """The edit-sheet conversion flow: one atomic PUT converts the currency and
    saves the items and assignments together, so no state exists where the
    stored foreign amounts count as rand."""
    a, b = await make_user("A"), await make_user("B")
    group = await make_group("g", [a.user, b.user])
    receipt = await seed_receipt(
        db_session, group, a.user, [("Snacks", "70.00")], status="confirmed", currency="USD"
    )

    # Without the confirmation flag the atomic save is rejected with the
    # structured 409 and nothing changes.
    unconfirmed = await client.put(
        f"/receipts/{receipt.id}/items",
        json={
            "paid_by": a.id,
            "currency": "ZAR",
            "items": [
                {
                    "description": "Snacks",
                    "amount": "70.00",
                    "shares": [{"user_id": b.id, "share_type": "full"}],
                }
            ],
        },
        headers=a.headers,
    )
    assert unconfirmed.status_code == 409, unconfirmed.text
    assert unconfirmed.json()["detail"]["code"] == "currency_conversion_required"
    stored = (await client.get(f"/receipts/{receipt.id}", headers=a.headers)).json()
    assert stored["currency"] == "USD"
    assert stored["status"] == "confirmed"

    # With the flag, one request converts and assigns.
    assigned = await client.put(
        f"/receipts/{receipt.id}/items",
        json={
            "paid_by": a.id,
            "currency": "ZAR",
            "confirm_currency_conversion": True,
            "items": [
                {
                    "description": "Snacks",
                    "amount": "70.00",
                    "shares": [{"user_id": b.id, "share_type": "full"}],
                }
            ],
        },
        headers=a.headers,
    )
    assert assigned.status_code == 200, assigned.text
    assert assigned.json()["status"] == "assigned"
    assert assigned.json()["currency"] == "ZAR"

    balances = (await client.get(f"/groups/{group.id}/balances", headers=a.headers)).json()
    by_user = {item["user_id"]: item["net_amount"] for item in balances["balances"]}
    assert by_user[a.id] == "70.00"
    assert by_user[b.id] == "-70.00"
    assert balances["excluded_receipts"] == []


async def test_still_foreign_receipt_items_saved_without_assignments(
    client, db_session, make_user, make_group
):
    """Item edits on a receipt that stays foreign are saved (without
    assignments); the receipt never contributes to balances."""
    a, b = await make_user("A"), await make_user("B")
    group = await make_group("g", [a.user, b.user])
    receipt = await seed_receipt(
        db_session, group, a.user, [("Snacks", "70.00")], status="confirmed", currency="USD"
    )

    response = await client.put(
        f"/receipts/{receipt.id}/items",
        json={"items": [{"description": "Snacks (converted)", "amount": "35.00"}]},
        headers=a.headers,
    )
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "confirmed"
    assert response.json()["currency"] == "USD"

    # The sheet follows up with the metadata PATCH (total converted to rand
    # would happen at conversion time; here the receipt stays USD).
    patched = await client.patch(
        f"/receipts/{receipt.id}", json={"total_amount": "35.00"}, headers=a.headers
    )
    assert patched.status_code == 200

    items = await get_items(db_session, receipt)
    assert [item.amount for item in items] == [Decimal("35.00")]

    balances = (await client.get(f"/groups/{group.id}/balances", headers=a.headers)).json()
    assert all(item["net_amount"] == "0.00" for item in balances["balances"])
    assert balances["excluded_receipts"] == [
        {
            "id": str(receipt.id),
            "nickname": "Test receipt",
            "merchant_name": None,
            "currency": "USD",
            "total_amount": "35.00",
        }
    ]


async def test_plain_item_replacement_resets_assigned_receipt(
    client, db_session, make_user, make_group
):
    a, b = await make_user("A"), await make_user("B")
    group = await make_group("g", [a.user, b.user])
    receipt = await seed_receipt(
        db_session, group, a.user, [("Milk", "40.00")], status="confirmed", paid_by=a.user
    )
    items = await get_items(db_session, receipt)
    from db_helpers import assign_full

    await assign_full(db_session, receipt, a.user, items, b.user)
    balances = (await client.get(f"/groups/{group.id}/balances", headers=a.headers)).json()
    by_user = {item["user_id"]: item["net_amount"] for item in balances["balances"]}
    assert by_user[a.id] == "40.00"
    assert by_user[b.id] == "-40.00"

    # Plain PUT without shares on an assigned receipt: back to confirmed.
    response = await client.put(
        f"/receipts/{receipt.id}/items",
        json={"items": [{"description": "Milk", "amount": "42.00"}]},
        headers=a.headers,
    )
    assert response.status_code == 200
    assert response.json()["status"] == "confirmed"
    balances = (await client.get(f"/groups/{group.id}/balances", headers=a.headers)).json()
    assert all(item["net_amount"] == "0.00" for item in balances["balances"])
    assert balances["is_settled"] is True

    # The reset receipt is discoverable in the awaiting-assignment list.
    listing = await client.get(
        f"/groups/{group.id}/receipts", params={"status": "confirmed"}, headers=a.headers
    )
    assert [r["id"] for r in listing.json()] == [str(receipt.id)]


async def test_atomic_item_save(client, db_session, make_user, make_group):
    a, b, c = await make_user("A"), await make_user("B"), await make_user("C")
    group = await make_group("g", [a.user, b.user, c.user])
    receipt = await seed_receipt(
        db_session, group, a.user, [("Milk", "30.00"), ("Bread", "10.02")],
        status="confirmed", paid_by=a.user,
    )


    payload = {
        "paid_by": a.id,
        "items": [
            {"description": "Milk", "amount": "30.00",
             "shares": [{"user_id": c.id, "share_type": "full"}]},
            {"description": "Bread", "amount": "10.02",
             "shares": [{"user_id": a.id, "share_type": "equal"},
                        {"user_id": b.id, "share_type": "equal"},
                        {"user_id": c.id, "share_type": "equal"}]},
        ],
    }
    response = await client.put(f"/receipts/{receipt.id}/items", json=payload, headers=a.headers)
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "assigned"
    assignments = await get_assignments(db_session, receipt)
    shares = {(str(assignment.user_id), str(assignment.share_amount)) for assignment in assignments}
    assert (c.id, "30.00") in shares
    # 10.02 among three: 3.34, 3.34, 3.34 → largest remainder gives 3.34/3.34/3.34? 1002/3 = 334 each
    assert sum(Decimal(str(assignment.share_amount)) for assignment in assignments) == Decimal("40.02")

    balances = (await client.get(f"/groups/{group.id}/balances", headers=a.headers)).json()
    by_user = {item["user_id"]: item["net_amount"] for item in balances["balances"]}
    assert by_user[a.id] == "36.68"
    assert by_user[b.id] == "-3.34"
    assert by_user[c.id] == "-33.34"

    # The items endpoint now reports the assignments.
    listing = await client.get(f"/receipts/{receipt.id}/items", headers=a.headers)
    by_description = {item["description"]: item for item in listing.json()}
    assert by_description["Milk"]["assignee"] == c.id
    assert {a_["user_id"] for a_ in by_description["Bread"]["assignments"]} == {a.id, b.id, c.id}


async def test_empty_item_list_rejected(client, db_session, make_user, make_group):
    a = await make_user("A")
    group = await make_group("g", [a.user])
    receipt = await seed_receipt(db_session, group, a.user, [("Milk", "30.00")])
    response = await client.put(f"/receipts/{receipt.id}/items", json={"items": []}, headers=a.headers)
    assert response.status_code == 400


async def test_zero_amount_items_rejected_not_500(client, db_session, make_user, make_group):
    a, b = await make_user("A"), await make_user("B")
    group = await make_group("g", [a.user, b.user])
    receipt = await seed_receipt(
        db_session, group, a.user, [("Milk", "30.00")], status="confirmed", paid_by=a.user
    )

    # Zero-amount item with a full assignee must be a 400, never a 500.
    full = await client.put(
        f"/receipts/{receipt.id}/items",
        json={
            "paid_by": a.id,
            "items": [
                {"description": "Freebie", "amount": "0.00",
                 "shares": [{"user_id": b.id, "share_type": "full"}]},
            ],
        },
        headers=a.headers,
    )
    assert full.status_code == 400, full.text

    # Plain replacement with a zero amount is also rejected.
    plain = await client.put(
        f"/receipts/{receipt.id}/items",
        json={"items": [{"description": "Freebie", "amount": "0.00"}]},
        headers=a.headers,
    )
    assert plain.status_code == 400, plain.text

    # Nothing changed.
    items = await get_items(db_session, receipt)
    assert [item.amount for item in items] == [Decimal("30.00")]
    assert (await client.get(f"/receipts/{receipt.id}", headers=a.headers)).json()["status"] == "confirmed"


async def test_atomic_save_rejected_leaves_nothing_changed(
    client, db_session, make_user, make_group
):
    a, b = await make_user("A"), await make_user("B")
    group = await make_group("g", [a.user, b.user])
    receipt = await seed_receipt(
        db_session, group, a.user, [("Milk", "30.00")], status="confirmed", paid_by=a.user
    )
    stranger = await make_user("Stranger")
    payload = {
        "paid_by": stranger.id,
        "items": [
            {"description": "Milk", "amount": "30.00",
             "shares": [{"user_id": b.id, "share_type": "full"}]},
        ],
    }
    response = await client.put(f"/receipts/{receipt.id}/items", json=payload, headers=a.headers)
    assert response.status_code == 400
    assert response.json()["detail"] == "paid_by must be a group member"
    items = await get_items(db_session, receipt)
    assert [item.amount for item in items] == [Decimal("30.00")]
    assert (await client.get(f"/receipts/{receipt.id}", headers=a.headers)).json()["status"] == "confirmed"



async def test_delete_receipt_with_unlinked_settlement_requires_confirmation(
    client, db_session, make_user, make_group
):
    from db_helpers import seed_unlinked_settlement

    a, b = await make_user("A"), await make_user("B")
    group = await make_group("g", [a.user, b.user])
    receipt = await seed_receipt(
        db_session, group, a.user, [("Milk", "100.00")], status="confirmed", paid_by=a.user
    )
    items = await get_items(db_session, receipt)
    from db_helpers import assign_full

    await assign_full(db_session, receipt, a.user, items, b.user)
    await seed_unlinked_settlement(db_session, group, b.user, a.user, "50.00")

    response = await client.delete(f"/receipts/{receipt.id}", headers=a.headers)
    assert response.status_code == 409
    detail = response.json()["detail"]
    assert detail["code"] == "delete_affects_settled_balances"
    assert {change["user_id"]: (change["before"], change["after"]) for change in detail["changes"]} == {
        a.id: ("50.00", "-50.00"),
        b.id: ("-50.00", "50.00"),
    }
    # Receipt survives.
    assert (await client.get(f"/receipts/{receipt.id}", headers=a.headers)).status_code == 200

    confirmed = await client.delete(
        f"/receipts/{receipt.id}", params={"confirm_balance_change": True}, headers=a.headers
    )
    assert confirmed.status_code == 204
    assert (await client.get(f"/receipts/{receipt.id}", headers=a.headers)).status_code == 404
    # Unlinked settlement remains.
    settlements = await client.get(f"/groups/{group.id}/settlements", headers=a.headers)
    assert len(settlements.json()) == 1


async def test_mark_receipt_paid_capped(client, db_session, make_user, make_group):
    from db_helpers import seed_unlinked_settlement

    a, b = await make_user("A"), await make_user("B")
    group = await make_group("g", [a.user, b.user])
    receipt = await seed_receipt(
        db_session, group, a.user, [("Milk", "50.00")], status="confirmed", paid_by=a.user
    )
    items = await get_items(db_session, receipt)
    from db_helpers import assign_full

    await assign_full(db_session, receipt, a.user, items, b.user)
    # B already settled 30; only 20 of the 50 share remains payable.
    await seed_unlinked_settlement(db_session, group, b.user, a.user, "30.00")

    marked = await client.post(
        f"/groups/{group.id}/receipts/{receipt.id}/mark-paid",
        json={"expected_amount": "20.00"},
        headers=b.headers,
    )
    assert marked.status_code == 200, marked.text
    balances = (await client.get(f"/groups/{group.id}/balances", headers=a.headers)).json()
    by_user = {item["user_id"]: item["net_amount"] for item in balances["balances"]}
    assert by_user[a.id] == "0.00"
    assert by_user[b.id] == "0.00"

    # Repeated marking is rejected.
    again = await client.post(
        f"/groups/{group.id}/receipts/{receipt.id}/mark-paid", headers=b.headers
    )
    assert again.status_code == 409


async def test_failed_reassignment_preserves_assignments(
    client, db_session, make_user, make_group
):
    a, b = await make_user("A"), await make_user("B")
    group = await make_group("g", [a.user, b.user])
    receipt = await seed_receipt(
        db_session, group, a.user, [("Milk", "30.00")], status="confirmed", paid_by=a.user
    )
    items = await get_items(db_session, receipt)
    from db_helpers import assign_full

    await assign_full(db_session, receipt, a.user, items, b.user)

    # Try to reassign to a too-large split: tiny total across 2 users is fine, so
    # instead use an unknown share type to trigger a 400 after allocation prep.
    response = await client.post(
        f"/receipts/{receipt.id}/assign",
        json={
            "paid_by": a.id,
            "assignments": [
                {"line_item_id": str(items[0].id),
                 "shares": [{"user_id": b.id, "share_type": "percentage"}]}
            ],
        },
        headers=a.headers,
    )
    assert response.status_code == 400
    assignments = await get_assignments(db_session, receipt)
    assert {str(assignment.user_id) for assignment in assignments} == {b.id}
