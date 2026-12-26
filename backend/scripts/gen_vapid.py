"""Make a VAPID key pair for wicket notifications and print it as environment lines.

    python scripts/gen_vapid.py

Put the two lines in the environment of the running service (the Render dashboard, or your local
.env, which is git-ignored). Do not commit them: the private key can send notifications as this site.
Keep the same pair across deploys, or every browser has to turn notifications on again."""
import base64

from cryptography.hazmat.primitives import serialization
from py_vapid import Vapid


def generate() -> tuple[str, str]:
    """(public key for the browser, private key for the server)."""
    vapid = Vapid()
    vapid.generate_keys()
    public = vapid.public_key.public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    private = vapid.private_key.private_bytes(
        serialization.Encoding.DER, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    return base64.urlsafe_b64encode(public).rstrip(b"=").decode(), base64.b64encode(private).decode()


if __name__ == "__main__":
    pub, priv = generate()
    print(f"VAPID_PUBLIC_KEY={pub}")
    print(f"VAPID_PRIVATE_KEY={priv}")
    print("VAPID_SUBJECT=mailto:you@example.com")
    print("# Use a contact address you read: push services use it to reach you if the site misbehaves.")
