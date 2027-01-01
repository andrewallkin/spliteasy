"""Endpoint tests for manual entries, settlements and member removal."""

from decimal import Decimal

import pytest

from db_helpers import seed_unlinked_settlement

pytestmark = pytest.mark.usefixtures("db")


async def create_entry(
    client, user, group, *, description="Groceries", total="50.00", split_type="equal",
    paid_by=None, splits=None,
):
    group_id = getattr(group, "id", group)
    payload = {
        "description": description,
        "total_amount": total,
        "split_type": split_type,
        "paid_by": paid_by or user.id,
        "splits": splits if splits is not None else [],
    }
    return await client.post(f"/groups/{group_id}/entries", json=payload, headers=user.headers)


async def get_detail(client, user, group_id, entry_id):
    return await client.get(f"/groups/{group_id}/entries/{entry_id}", headers=user.headers)


async def patch_entry(client, user, group_id, entry_id, payload, **params):
    return await client.patch(
        f"/groups/{group_id}/entries/{entry_id}",
        json=payload,
        params=params or None,
        headers=user.headers,
    )


async def test_tiny_equal_splits_are_rejected_before_writing(client, make_user, make_group):
    a, b, c, d = await make_user("A"), await make_user("B"), await make_user("C"), await make_user("D")
    group = await make_group("g", [a.user, b.user, c.user, d.user])
    for total in ("0.01", "0.02"):
        for splits in ([], [{"user_id": b.id}, {"user_id": c.id}, {"user_id": d.id}]):
            response = await create_entry(
                client, a, group, total=total,
                splits=splits if splits else None,
            )
            assert response.status_code == 400, response.text
            assert "too small to split equally" in response.json()["detail"]
    listed = await client.get(f"/groups/{group.id}/entries", headers=a.headers)
    assert listed.json() == []


async def test_minimum_equal_split_boundary(client, make_user, make_group):
    a, b, c, d = await make_user("A"), await make_user("B"), await make_user("C"), await make_user("D")
    group = await make_group("g", [a.user, b.user, c.user, d.user])
    response = await create_entry(client, a, group, total="0.04", description="Gum")
    assert response.status_code == 201, response.text
    detail = await get_detail(client, a, group.id, response.json()["id"])
    amounts = sorted(split["amount"] for split in detail.json()["splits"])
    assert amounts == ["0.01", "0.01", "0.01", "0.01"]

    response = await create_entry(client, a, group, total="0.05", description="More gum")
    detail = await get_detail(client, a, group.id, response.json()["id"])
    amounts = sorted(split["amount"] for split in detail.json()["splits"])
    assert amounts == ["0.01", "0.01", "0.01", "0.02"]


async def test_largest_remainder_equal_split(client, make_user, make_group):
    users = [await make_user(name) for name in ("A", "B", "C", "D", "E", "F", "G")]
    group = await make_group("g", [u.user for u in users])
    response = await create_entry(client, users[0], group, total="100.00")
    assert response.status_code == 201
    detail = await get_detail(client, users[0], group.id, response.json()["id"])
    amounts = sorted(split["amount"] for split in detail.json()["splits"])
    assert amounts[0] == "14.28"
    assert amounts[-1] == "14.29"
    assert sum(Decimal(amount) for amount in amounts) == Decimal("100.00")


async def test_equal_subset_preserved_on_description_patch(client, make_user, make_group):
    a, b, c, d = await make_user("A"), await make_user("B"), await make_user("C"), await make_user("D")
    group = await make_group("g", [a.user, b.user, c.user, d.user])
    created = await create_entry(
        client, a, group, total="50.00", splits=[{"user_id": b.id}, {"user_id": c.id}],
        paid_by=a.id,
    )
    entry_id = created.json()["id"]

    response = await patch_entry(client, a, group.id, entry_id, {"description": "New name"})
    assert response.status_code == 200
    splits = response.json()["splits"]
    assert {split["user_id"] for split in splits} == {b.id, c.id}
    assert {split["amount"] for split in splits} == {"25.00"}

    # Amount change also preserves the original participants
    response = await patch_entry(client, a, group.id, entry_id, {"total_amount": "100.00"})
    splits = response.json()["splits"]
    assert {split["user_id"] for split in splits} == {b.id, c.id}
    assert {split["amount"] for split in splits} == {"50.00"}

    # Omitted splits preserve participants
    response = await patch_entry(
        client, a, group.id, entry_id, {"description": "New name", "splits": None}
    )
    assert {split["user_id"] for split in response.json()["splits"]} == {b.id, c.id}


async def test_empty_splits_on_equal_means_all_current_members(client, make_user, make_group):
    a, b, c = await make_user("A"), await make_user("B"), await make_user("C")
    group = await make_group("g", [a.user, b.user, c.user])
    created = await create_entry(
        client, a, group, total="60.00", splits=[{"user_id": b.id}], paid_by=a.id,
    )
    entry_id = created.json()["id"]
    response = await patch_entry(client, a, group.id, entry_id, {"splits": []})
    assert response.status_code == 200
    splits = response.json()["splits"]
    assert {split["user_id"] for split in splits} == {a.id, b.id, c.id}


async def test_new_member_not_added_when_patching_old_expense(client, make_user, make_group):
    a, b = await make_user("A"), await make_user("B")
    group = await make_group("g", [a.user, b.user])
    created = await create_entry(client, a, group, total="60.00")
    entry_id = created.json()["id"]

    c = await make_user("C")
    # Invite C so they join the group.
    invite = await client.post(
        f"/groups/{group.id}/invite", json={"email": c.user.email}, headers=a.headers
    )
    assert invite.status_code == 201, invite.text
    joined = await client.post(
        f"/groups/{group.id}/join",
        json={"invitation_id": invite.json()["invitation_id"]},
        headers=c.headers,
    )
    assert joined.status_code == 200

    response = await patch_entry(client, a, group.id, entry_id, {"total_amount": "90.00"})
    assert response.status_code == 200
    splits = response.json()["splits"]
    assert {split["user_id"] for split in splits} == {a.id, b.id}
    assert {split["amount"] for split in splits} == {"45.00"}


async def test_percentage_split_for_three_members(client, make_user, make_group):
    a, b, c = await make_user("A"), await make_user("B"), await make_user("C")
    group = await make_group("g", [a.user, b.user, c.user])
    response = await create_entry(
        client, a, group, total="200.00", split_type="percentage",
        splits=[
            {"user_id": a.id, "percentage": "50"},
            {"user_id": b.id, "percentage": "30"},
            {"user_id": c.id, "percentage": "20"},
        ],
    )
    assert response.status_code == 201, response.text
    detail = await get_detail(client, a, group.id, response.json()["id"])
    amounts = {split["user_id"]: split["amount"] for split in detail.json()["splits"]}
    assert amounts == {a.id: "100.00", b.id: "60.00", c.id: "40.00"}
    percentages = {split["user_id"]: split["percentage"] for split in detail.json()["splits"]}
    assert percentages == {a.id: "50.00", b.id: "30.00", c.id: "20.00"}


async def test_percentage_sum_must_be_exactly_100(client, make_user, make_group):
    a, b, c = await make_user("A"), await make_user("B"), await make_user("C")
    group = await make_group("g", [a.user, b.user, c.user])
    for bad in (("50", "29.99", "20"), ("50", "30", "20.01")):
        response = await create_entry(
            client, a, group, total="200.00", split_type="percentage",
            splits=[
                {"user_id": a.id, "percentage": bad[0]},
                {"user_id": b.id, "percentage": bad[1]},
                {"user_id": c.id, "percentage": bad[2]},
            ],
        )
        assert response.status_code == 400
        assert response.json()["detail"] == "Percentage must equal 100"
    rows = await client.get(f"/groups/{group.id}/entries", headers=a.headers)
    assert rows.json() == []


async def test_exact_split(client, make_user, make_group):
    a, b, c = await make_user("A"), await make_user("B"), await make_user("C")
    group = await make_group("g", [a.user, b.user, c.user])
    response = await create_entry(
        client, a, group, total="200.00", split_type="exact",
        splits=[
            {"user_id": a.id, "amount": "100.00"},
            {"user_id": b.id, "amount": "60.00"},
            {"user_id": c.id, "amount": "40.00"},
        ],
    )
    assert response.status_code == 201, response.text
    detail = await get_detail(client, a, group.id, response.json()["id"])
    amounts = {split["user_id"]: split["amount"] for split in detail.json()["splits"]}
    assert amounts == {a.id: "100.00", b.id: "60.00", c.id: "40.00"}

    short = await create_entry(
        client, a, group, total="200.00", split_type="exact",
        splits=[{"user_id": b.id, "amount": "199.99"}],
    )
    assert short.status_code == 400
    assert "differs from the expense total" in short.json()["detail"]


async def test_exact_expense_patch_without_splits_reuses_stored_amounts(
    client, make_user, make_group
):
    a, b, c = await make_user("A"), await make_user("B"), await make_user("C")
    group = await make_group("g", [a.user, b.user, c.user])
    created = await create_entry(
        client, a, group, total="200.00", split_type="exact",
        splits=[
            {"user_id": a.id, "amount": "100.00"},
            {"user_id": b.id, "amount": "60.00"},
            {"user_id": c.id, "amount": "40.00"},
        ],
    )
    entry_id = created.json()["id"]

    # Payer change with the total unchanged: stored amounts are reused.
    response = await patch_entry(client, a, group.id, entry_id, {"paid_by": b.id})
    assert response.status_code == 200, response.text
    amounts = {split["user_id"]: split["amount"] for split in response.json()["splits"]}
    assert amounts == {a.id: "100.00", b.id: "60.00", c.id: "40.00"}

    # Changing the total without new exact amounts still requires splits.
    response = await patch_entry(client, a, group.id, entry_id, {"total_amount": "180.00"})
    assert response.status_code == 400
    assert "no longer match the new total" in response.json()["detail"]


async def test_amount_patch_without_splits_preserving_former_member(
    client, db_session, make_user, make_group
):
    a, b, c = await make_user("A"), await make_user("B"), await make_user("C")
    group = await make_group("g", [a.user, b.user, c.user])
    created = await create_entry(
        client, a, group, total="90.00",
        splits=[{"user_id": b.id}, {"user_id": c.id}],
        paid_by=a.id,
    )
    entry_id = created.json()["id"]
    from sqlalchemy import select

    from app.models.group_member import GroupMember
    from db_helpers import seed_unlinked_settlement

    # C settles fully and leaves; their balance is zero.
    await seed_unlinked_settlement(db_session, group, c.user, a.user, "45.00")
    member = (
        await db_session.scalars(
            select(GroupMember).where(
                GroupMember.group_id == group.id, GroupMember.user_id == c.id
            )
        )
    ).one()
    await db_session.delete(member)
    await db_session.commit()

    # Changing the amount without splits preserves the original participants
    # (including the departed C), and the former-member guard rejects the
    # change because it would give C a non-zero balance again. The former-member
    # check takes priority over the settlement confirmation.
    response = await patch_entry(client, a, group.id, entry_id, {"total_amount": "100.00"})
    assert response.status_code == 409
    assert "former member" in response.json()["detail"]


async def test_shares_split(client, make_user, make_group):
    a, b, c = await make_user("A"), await make_user("B"), await make_user("C")
    group = await make_group("g", [a.user, b.user, c.user])
    response = await create_entry(
        client, a, group, total="120.00", split_type="shares",
        splits=[
            {"user_id": a.id, "weight": "1"},
            {"user_id": b.id, "weight": "2"},
            {"user_id": c.id, "weight": "3"},
        ],
    )
    assert response.status_code == 201, response.text
    detail = await get_detail(client, a, group.id, response.json()["id"])
    amounts = {split["user_id"]: split["amount"] for split in detail.json()["splits"]}
    assert amounts == {a.id: "20.00", b.id: "40.00", c.id: "60.00"}
    weights = {split["user_id"]: split["weight"] for split in detail.json()["splits"]}
    assert weights == {a.id: "1.00", b.id: "2.00", c.id: "3.00"}


async def test_fractional_weights(client, make_user, make_group):
    a, b = await make_user("A"), await make_user("B")
    group = await make_group("g", [a.user, b.user])
    response = await create_entry(
        client, a, group, total="100.00", split_type="shares",
        splits=[{"user_id": a.id, "weight": "0.5"}, {"user_id": b.id, "weight": "1.5"}],
    )
    assert response.status_code == 201
    detail = await get_detail(client, a, group.id, response.json()["id"])
    amounts = {split["user_id"]: split["amount"] for split in detail.json()["splits"]}
    assert amounts == {a.id: "25.00", b.id: "75.00"}


async def test_split_users_must_be_unique_members(client, make_user, make_group):
    a, b = await make_user("A"), await make_user("B")
    group = await make_group("g", [a.user, b.user])
    stranger = await make_user("Stranger")
    response = await create_entry(
        client, a, group, total="100.00",
        splits=[{"user_id": b.id}, {"user_id": stranger.id}],
    )
    assert response.status_code == 400
    assert response.json()["detail"] == "Split users must be group members"

    response = await create_entry(
        client, a, group, total="100.00",
        splits=[{"user_id": b.id}, {"user_id": b.id}],
    )
    assert response.status_code == 400
    assert response.json()["detail"] == "Duplicate split users are not allowed"

    response = await create_entry(
        client, a, group, total="100.00", split_type="shares",
        splits=[{"user_id": b.id}, {"user_id": b.id, "weight": "2"}],
    )
    assert response.status_code == 400


async def test_fields_not_of_the_split_type_rejected(client, make_user, make_group):
    a, b = await make_user("A"), await make_user("B")
    group = await make_group("g", [a.user, b.user])
    response = await create_entry(
        client, a, group, total="100.00",
        splits=[{"user_id": b.id, "percentage": "50"}],
    )
    assert response.status_code == 400
    assert "not used for equal splits" in response.json()["detail"]


async def test_settlement_receiver_credit_cap(client, make_user, make_group):
    a, b, c = await make_user("A"), await make_user("B"), await make_user("C")
    group = await make_group("g", [a.user, b.user, c.user])
    # A paid 10 for C, B paid 40 for C.
    await create_entry(client, a, group, total="10.00", splits=[{"user_id": c.id}], paid_by=a.id)
    await create_entry(client, b, group, total="40.00", splits=[{"user_id": c.id}], paid_by=b.id)

    balances = (await client.get(f"/groups/{group.id}/balances", headers=a.headers)).json()
    by_user = {item["user_id"]: Decimal(item["net_amount"]) for item in balances["balances"]}
    assert by_user[a.id] == Decimal("10.00")
    assert by_user[b.id] == Decimal("40.00")
    assert by_user[c.id] == Decimal("-50.00")

    too_much_for_a = await client.post(
        f"/groups/{group.id}/settlements",
        json={"paid_by": c.id, "paid_to": a.id, "amount": "10.01"},
        headers=a.headers,
    )
    assert too_much_for_a.status_code == 400
    assert "owed to the receiver" in too_much_for_a.json()["detail"]

    all_to_a = await client.post(
        f"/groups/{group.id}/settlements",
        json={"paid_by": c.id, "paid_to": a.id, "amount": "50.00"},
        headers=a.headers,
    )
    assert all_to_a.status_code == 400

    exact = await client.post(
        f"/groups/{group.id}/settlements",
        json={"paid_by": c.id, "paid_to": a.id, "amount": "10.00"},
        headers=a.headers,
    )
    assert exact.status_code == 201

    partial = await client.post(
        f"/groups/{group.id}/settlements",
        json={"paid_by": c.id, "paid_to": b.id, "amount": "5.00"},
        headers=a.headers,
    )
    assert partial.status_code == 201


async def test_settlement_direction_checks_unchanged(client, make_user, make_group):
    a, b = await make_user("A"), await make_user("B")
    group = await make_group("g", [a.user, b.user])
    same = await client.post(
        f"/groups/{group.id}/settlements",
        json={"paid_by": a.id, "paid_to": a.id, "amount": "5.00"},
        headers=a.headers,
    )
    assert same.status_code == 400
    wrong_direction = await client.post(
        f"/groups/{group.id}/settlements",
        json={"paid_by": a.id, "paid_to": b.id, "amount": "5.00"},
        headers=a.headers,
    )
    assert wrong_direction.status_code == 400
    assert wrong_direction.json()["detail"] == "Settlement direction does not match balance"


async def test_mark_paid_capped_after_settle_page_payment(
    client, db_session, make_user, make_group
):
    a, b = await make_user("A"), await make_user("B")
    group = await make_group("g", [a.user, b.user])
    created = await create_entry(client, a, group, total="100.00")
    entry_id = created.json()["id"]

    # B settles R50 on the Settle page (unlinked settlement); both balances are 0.
    await seed_unlinked_settlement(db_session, group, b.user, a.user, "50.00")

    # Marking the same expense as paid again is rejected: nothing is owed.
    response = await client.post(
        f"/groups/{group.id}/entries/{entry_id}/mark-paid", headers=b.headers
    )
    assert response.status_code == 409
    assert "Nothing is currently owed" in response.json()["detail"]

    detail = await get_detail(client, b, group.id, entry_id)
    assert detail.json()["can_mark_paid"] is False

    # Undo the settle-page payment: the share can be marked paid again.
    from sqlalchemy import delete

    from app.models.manual_entry import Settlement

    await db_session.execute(delete(Settlement).where(Settlement.group_id == group.id))
    await db_session.commit()

    response = await client.post(
        f"/groups/{group.id}/entries/{entry_id}/mark-paid",
        json={"expected_amount": "50.00"},
        headers=b.headers,
    )
    assert response.status_code == 200, response.text
    # After recording, nothing more can be marked for this expense.
    assert response.json()["can_mark_paid"] is False
    balances = (await client.get(f"/groups/{group.id}/balances", headers=a.headers)).json()
    assert {i["user_id"]: i["net_amount"] for i in balances["balances"]} == {
        a.id: "0.00",
        b.id: "0.00",
    }


async def test_mark_paid_expected_amount_mismatch(client, make_user, make_group):
    a, b = await make_user("A"), await make_user("B")
    group = await make_group("g", [a.user, b.user])
    created = await create_entry(client, a, group, total="100.00")
    entry_id = created.json()["id"]
    response = await client.post(
        f"/groups/{group.id}/entries/{entry_id}/mark-paid",
        json={"expected_amount": "40.00"},
        headers=b.headers,
    )
    assert response.status_code == 409
    assert "amount that can be recorded has changed" in response.json()["detail"]
    settlements = await client.get(f"/groups/{group.id}/settlements", headers=a.headers)
    assert settlements.json() == []


async def test_mark_paid_partial_share_is_capped(client, db_session, make_user, make_group):
    a, b = await make_user("A"), await make_user("B")
    group = await make_group("g", [a.user, b.user])
    created = await create_entry(client, a, group, total="100.00")
    entry_id = created.json()["id"]
    # B's share is 50; B already paid 30 elsewhere, so only R20 can be recorded.
    await seed_unlinked_settlement(db_session, group, b.user, a.user, "30.00")

    detail_before = await get_detail(client, b, group.id, entry_id)
    assert detail_before.json()["mark_paid_amount"] == "20.00"
    assert detail_before.json()["can_mark_paid"] is True

    response = await client.post(
        f"/groups/{group.id}/entries/{entry_id}/mark-paid", headers=b.headers
    )
    assert response.status_code == 200, response.text
    balances = (await client.get(f"/groups/{group.id}/balances", headers=a.headers)).json()
    assert {i["user_id"]: i["net_amount"] for i in balances["balances"]} == {
        a.id: "0.00",
        b.id: "0.00",
    }


async def test_delete_entry_with_unlinked_settlement_requires_confirmation(
    client, db_session, make_user, make_group
):
    a, b = await make_user("A"), await make_user("B")
    group = await make_group("g", [a.user, b.user])
    created = await create_entry(client, a, group, total="100.00")
    entry_id = created.json()["id"]
    await seed_unlinked_settlement(db_session, group, b.user, a.user, "50.00")

    response = await client.delete(f"/groups/{group.id}/entries/{entry_id}", headers=a.headers)
    assert response.status_code == 409
    detail = response.json()["detail"]
    assert detail["code"] == "delete_affects_settled_balances"
    assert {change["user_id"]: (change["before"], change["after"]) for change in detail["changes"]} == {
        a.id: ("0.00", "-50.00"),
        b.id: ("0.00", "50.00"),
    }

    # The entry still exists and nothing changed.
    still_there = await get_detail(client, a, group.id, entry_id)
    assert still_there.status_code == 200

    confirmed = await client.delete(
        f"/groups/{group.id}/entries/{entry_id}",
        params={"confirm_balance_change": True},
        headers=a.headers,
    )
    assert confirmed.status_code == 204
    gone = await get_detail(client, a, group.id, entry_id)
    assert gone.status_code == 404
    settlements = await client.get(f"/groups/{group.id}/settlements", headers=a.headers)
    assert len(settlements.json()) == 1


async def test_delete_entry_without_settlements_needs_no_confirmation(
    client, make_user, make_group
):
    a, b = await make_user("A"), await make_user("B")
    group = await make_group("g", [a.user, b.user])
    created = await create_entry(client, a, group, total="100.00", splits=[{"user_id": b.id}])
    response = await client.delete(f"/groups/{group.id}/entries/{created.json()['id']}", headers=a.headers)
    assert response.status_code == 204


async def test_structural_edit_with_unlinked_settlement_requires_confirmation(
    client, db_session, make_user, make_group
):
    a, b = await make_user("A"), await make_user("B")
    group = await make_group("g", [a.user, b.user])
    created = await create_entry(client, a, group, total="100.00")
    entry_id = created.json()["id"]
    await seed_unlinked_settlement(db_session, group, b.user, a.user, "50.00")

    response = await patch_entry(client, a, group.id, entry_id, {"total_amount": "80.00"})
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "delete_affects_settled_balances"

    confirmed = await patch_entry(
        client, a, group.id, entry_id, {"total_amount": "80.00"}, confirm_balance_change=True
    )
    assert confirmed.status_code == 200
    amounts = {split["user_id"]: split["amount"] for split in confirmed.json()["splits"]}
    assert amounts[b.id] == "40.00"

    # Metadata-only edits never need confirmation.
    meta = await patch_entry(client, a, group.id, entry_id, {"description": "Just a rename"})
    assert meta.status_code == 200


async def test_member_with_debt_cannot_be_removed(client, make_user, make_group):
    a, b, c = await make_user("A"), await make_user("B"), await make_user("C")
    group = await make_group("g", [a.user, b.user, c.user])
    await create_entry(client, a, group, total="90.00")
    response = await client.delete(f"/groups/{group.id}/members/{c.id}", headers=a.headers)
    assert response.status_code == 409
    assert "must settle their balance before leaving the group (owes R30.00)" in response.json()["detail"]
    members = await client.get(f"/groups/{group.id}/members", headers=a.headers)
    assert len(members.json()) == 3


async def test_creditor_cannot_be_removed(client, make_user, make_group):
    a, b, c = await make_user("A"), await make_user("B"), await make_user("C")
    group = await make_group("g", [a.user, b.user, c.user])
    await create_entry(client, a, group, total="90.00")
    response = await client.delete(f"/groups/{group.id}/members/{a.id}", headers=a.headers)
    assert response.status_code == 409
    assert "is owed R60.00" in response.json()["detail"]


async def test_settled_member_can_be_removed(client, db_session, make_user, make_group):
    a, b, c = await make_user("A"), await make_user("B"), await make_user("C")
    group = await make_group("g", [a.user, b.user, c.user])
    await create_entry(client, a, group, total="90.00")
    # C settles their 30 with A on the Settle page.
    await seed_unlinked_settlement(db_session, group, c.user, a.user, "30.00")
    response = await client.delete(f"/groups/{group.id}/members/{c.id}", headers=c.headers)
    assert response.status_code == 204
    balances = (await client.get(f"/groups/{group.id}/balances", headers=a.headers)).json()
    by_user = {item["user_id"]: Decimal(item["net_amount"]) for item in balances["balances"]}
    assert by_user[a.id] == Decimal("30.00")
    assert by_user[b.id] == Decimal("-30.00")
    assert c.id not in by_user  # zero-balance former members disappear
    assert sum(by_user.values()) == Decimal("0.00")


async def test_legacy_former_member_balance_visible_and_settleable(
    client, db_session, make_user, make_group
):
    a, b = await make_user("A"), await make_user("B")
    group = await make_group("g", [a.user, b.user])
    await create_entry(client, a, group, total="90.00", splits=[{"user_id": b.id}])
    from sqlalchemy import select

    from app.models.group_member import GroupMember

    # Simulate legacy data: B was removed while owing money.
    member = (
        await db_session.scalars(
            select(GroupMember).where(
                GroupMember.group_id == group.id, GroupMember.user_id == b.id
            )
        )
    ).one()
    await db_session.delete(member)
    await db_session.commit()

    balances = (await client.get(f"/groups/{group.id}/balances", headers=a.headers)).json()
    former = [item for item in balances["balances"] if item["user_id"] == b.id]
    assert len(former) == 1
    assert former[0]["is_former_member"] is True
    assert former[0]["display_name"] == "B"
    assert Decimal(former[0]["net_amount"]) == Decimal("-90.00")

    # A current member can record a settlement with the former member.
    response = await client.post(
        f"/groups/{group.id}/settlements",
        json={"paid_by": b.id, "paid_to": a.id, "amount": "90.00"},
        headers=a.headers,
    )
    assert response.status_code == 201
    balances = (await client.get(f"/groups/{group.id}/balances", headers=a.headers)).json()
    assert all(item["user_id"] != b.id for item in balances["balances"])
    assert balances["is_settled"] is True

    suggestions = (
        await client.get(f"/groups/{group.id}/balances/suggested-settlements", headers=a.headers)
    ).json()
    assert suggestions == []


async def test_later_change_cannot_reopen_former_member_balance(
    client, db_session, make_user, make_group
):
    a, b, c = await make_user("A"), await make_user("B"), await make_user("C")
    group = await make_group("g", [a.user, b.user, c.user])
    await create_entry(client, a, group, total="90.00")
    from sqlalchemy import select

    from app.models.group_member import GroupMember
    from db_helpers import seed_unlinked_settlement as _seed

    await _seed(db_session, group, c.user, a.user, "30.00")
    member = (
        await db_session.scalars(
            select(GroupMember).where(
                GroupMember.group_id == group.id, GroupMember.user_id == c.id
            )
        )
    ).one()
    await db_session.delete(member)
    await db_session.commit()

    # Deleting the expense would remove C's zeroed balance origin and reopen debt.
    rows = await client.get(f"/groups/{group.id}/entries", headers=a.headers)
    entry_id = rows.json()[0]["id"]
    response = await client.delete(f"/groups/{group.id}/entries/{entry_id}", headers=a.headers)
    assert response.status_code == 409
    assert "former member" in response.json()["detail"]


async def test_group_accepts_third_and_fourth_member(client, make_user, make_group):
    a, b = await make_user("A"), await make_user("B")
    group = await make_group("g", [a.user, b.user])
    for name in ("C", "D"):
        user = await make_user(name)
        invite = await client.post(
            f"/groups/{group.id}/invite", json={"email": user.user.email}, headers=a.headers
        )
        joined = await client.post(
            f"/groups/{group.id}/join",
            json={"invitation_id": invite.json()["invitation_id"]},
            headers=user.headers,
        )
        assert joined.status_code == 200
    members = await client.get(f"/groups/{group.id}/members", headers=a.headers)
    assert len(members.json()) == 4
    created = await create_entry(client, a, group, total="90.00")
    assert created.status_code == 201
    detail = await get_detail(client, a, group.id, created.json()["id"])
    assert {split["amount"] for split in detail.json()["splits"]} == {"22.50"}


async def test_money_amounts_reject_sub_cent_and_overflow(client, make_user, make_group):
    a, b = await make_user("A"), await make_user("B")
    group = await make_group("g", [a.user, b.user])
    bad_totals = ["10.005", "NaN", "Infinity", "100000000.00"]
    for total in bad_totals:
        response = await client.post(
            f"/groups/{group.id}/entries",
            json={
                "description": "x",
                "total_amount": total,
                "split_type": "equal",
                "paid_by": a.id,
                "splits": [],
            },
            headers=a.headers,
        )
        assert response.status_code == 422, f"{total}: {response.text}"
    rows = await client.get(f"/groups/{group.id}/entries", headers=a.headers)
    assert rows.json() == []

    owed = await create_entry(client, a, group, total="10.50", splits=[{"user_id": b.id}])
    assert owed.status_code == 201
    for amount in ("10.005", "NaN"):
        response = await client.post(
            f"/groups/{group.id}/settlements",
            json={"paid_by": b.id, "paid_to": a.id, "amount": amount},
            headers=a.headers,
        )
        assert response.status_code == 422
    # "10.500" is accepted as 10.50.
    response = await client.post(
        f"/groups/{group.id}/settlements",
        json={"paid_by": b.id, "paid_to": a.id, "amount": "10.500"},
        headers=a.headers,
    )
    assert response.status_code == 201, response.text

