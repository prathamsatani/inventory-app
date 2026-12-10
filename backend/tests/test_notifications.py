from src.db import Session
from src.notifications.models import Notification
from src.notifications.service import notify

URL = "/api/v1/notifications"


def _notify(db, user, n=1):
    for i in range(n):
        notify(db, [user.id], "cart.created", f"msg {i}", "cart", i)
    db.commit()


def test_list_returns_only_own_rows_newest_first(client, db, make_user, as_user):
    me, other = make_user(), make_user()
    _notify(db, me, 3)
    _notify(db, other)
    as_user(me)
    body = client.get(URL).json()
    assert body["total"] == 3
    ids = [n["id"] for n in body["items"]]
    assert ids == sorted(ids, reverse=True)  # same created_at; id breaks the tie
    assert set(body["items"][0]) == {
        "id",
        "type",
        "message",
        "entity_type",
        "entity_id",
        "created_at",
        "read_at",
        "channel_status",
        "data",
    }


def test_list_unread_filter_and_pagination(client, db, make_user, as_user):
    me = as_user(make_user())
    _notify(db, me, 3)
    first = db.all(Notification, me.id)[0]
    assert client.post(f"{URL}/{first.id}/read").status_code == 204
    assert client.get(URL, params={"unread": True}).json()["total"] == 2
    page = client.get(URL, params={"limit": 1, "offset": 1}).json()
    assert page["total"] == 3 and len(page["items"]) == 1


def test_cannot_mark_someone_elses_notification(client, db, make_user, as_user):
    other = make_user()
    _notify(db, other)
    (theirs,) = db.all(Notification, other.id)
    as_user(make_user())
    assert client.post(f"{URL}/{theirs.id}/read").status_code == 404
    assert client.post(f"{URL}/999999/read").status_code == 404
    assert Session().get(Notification, theirs.id, other.id).read_at is None


def test_unread_count_etag_and_304(client, db, make_user, as_user):
    me = as_user(make_user())
    _notify(db, me, 2)
    r = client.get(f"{URL}/unread-count")
    assert r.json() == {"count": 2}
    etag = r.headers["etag"]
    again = client.get(f"{URL}/unread-count", headers={"If-None-Match": etag})
    assert again.status_code == 304 and again.headers["etag"] == etag
    _notify(db, me)
    changed = client.get(f"{URL}/unread-count", headers={"If-None-Match": etag})
    assert changed.status_code == 200 and changed.json() == {"count": 3}


def test_read_all_marks_only_mine(client, db, make_user, as_user):
    me, other = make_user(), make_user()
    _notify(db, me, 2)
    _notify(db, other)
    as_user(me)
    assert client.post(f"{URL}/read-all").status_code == 204
    assert client.get(f"{URL}/unread-count").json() == {"count": 0}
    as_user(other)
    assert client.get(f"{URL}/unread-count").json() == {"count": 1}
