"""Runnable self-check for the RBAC resolver. `python -m pytest` or run directly."""

from types import SimpleNamespace

from src.auth.permissions import effective_permissions


def _role(id, perms, parent=None):
    return SimpleNamespace(id=id, permissions=list(perms), parent=parent)


def _user(role, overrides=()):
    return SimpleNamespace(role=role, overrides={p: a for a, p in overrides})


def test_inherits_up_the_hierarchy():
    staff = _role(1, ["item:read"])
    manager = _role(2, ["item:delete"], parent=staff)
    assert effective_permissions(_user(manager)) == {"item:read", "item:delete"}


def test_override_deny_beats_inherited_grant():
    staff = _role(1, ["item:read"])
    manager = _role(2, ["item:delete"], parent=staff)
    user = _user(manager, overrides=[(False, "item:delete")])
    assert effective_permissions(user) == {"item:read"}


def test_override_allow_adds_permission_role_lacks():
    staff = _role(1, ["item:read"])
    user = _user(staff, overrides=[(True, "item:export")])
    assert effective_permissions(user) == {"item:read", "item:export"}


def test_cycle_does_not_hang():
    a = _role(1, ["a"])
    b = _role(2, ["b"], parent=a)
    a.parent = b  # deliberate loop
    assert effective_permissions(_user(a)) == {"a", "b"}


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print(f"ok: {name}")
