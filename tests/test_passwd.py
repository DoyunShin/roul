import string
import unittest
from unittest.mock import patch

from roul.passwd import generate, generate_hard


class PasswordTests(unittest.TestCase):
    def test_secure_choice_and_alphabets(self) -> None:
        for generator, extra in ((generate, ""), (generate_hard, string.punctuation)):
            alphabet = string.ascii_letters + string.digits + extra
            with self.subTest(generator=generator), patch("secrets.choice", side_effect=lambda chars: chars[-1]) as choice:
                self.assertEqual(generator(len=12), alphabet[-1] * 12)
                self.assertEqual(choice.call_count, 12)
                choice.assert_called_with(alphabet)
