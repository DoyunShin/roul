import secrets
import string


def generate(len: int) -> str:
    """Generate an alphanumeric password.

    Args:
        len: Number of characters.

    Returns:
        A randomly generated password.
    """
    alphabet = string.ascii_letters + string.digits
    return ''.join(secrets.choice(alphabet) for _ in range(len))


def generate_hard(len: int) -> str:
    """Generate a password using letters, digits and punctuation.

    Args:
        len: Number of characters.

    Returns:
        A randomly generated password.
    """
    alphabet = string.ascii_letters + string.digits + string.punctuation
    return ''.join(secrets.choice(alphabet) for _ in range(len))
