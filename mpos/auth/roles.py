"""Site roles. A role gives access to one tab; admins (the built-in admin account and any user
marked IS_ADMIN) have every role plus the Admin tab. Add a role here and in mpos-frontend/src/App.tsx to protect a new tab."""

SALE_POSTING = "SALE_POSTING"
REPORTS = "REPORTS"
ECOM = "ECOM"  # E-com Orders tab: vendor orders (V2 Dispatch, app/portal.py)
DEVICES = "DEVICES"  # mPOS device control: location HO = every store, a store code = that store's approver
ADMIN = "ADMIN"  # not a role users are given - admin users have MPOS_USERS.IS_ADMIN instead

ROLES = {
    SALE_POSTING: "Sale Posting Download",
    REPORTS: "Reports",
    DEVICES: "mPOS Devices",
    ECOM: "E-com Orders",
}


def clean(roles):
    """Valid, de-duplicated role list in ROLES order."""
    wanted = {r.strip().upper() for r in roles if r and r.strip()}
    return [r for r in ROLES if r in wanted]
