#!/usr/bin/env python3
"""Print the stored form of an admin password, for /etc/prepperbox.admin.

The installer runs this once when the admin password is set. The password is
read from the ADMIN_PASS environment variable, not the command line, so it does
not show up in the process list. Output: pbkdf2_sha256$<rounds>$<salt>$<digest>,
which admin.py's hash_matches() checks. PBKDF2 is deliberately slow, so a copy
of the file cannot be searched quickly.
"""
import hashlib
import os
import secrets
import sys

ROUNDS = 600_000


def hash_password(password, salt=None, rounds=ROUNDS):
    salt = salt or secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), rounds).hex()
    return f"pbkdf2_sha256${rounds}${salt}${digest}"


if __name__ == "__main__":
    password = os.environ.get("ADMIN_PASS", "")
    if not password:
        sys.exit("ADMIN_PASS is not set")
    print(hash_password(password))
