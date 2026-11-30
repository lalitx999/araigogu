"""Accept passwords carried over from the old PHP site (password_hash(): bcrypt, "$2y$10$...").

Stored as "php_bcrypt$<original hash>". Django checks it with this hasher and, because it is not the
preferred hasher, re-hashes the password with the default one on the first successful login.
"""
import bcrypt
from django.contrib.auth.hashers import BasePasswordHasher, mask_hash
from django.utils.crypto import constant_time_compare


class PHPBcryptHasher(BasePasswordHasher):
    algorithm = "php_bcrypt"

    def encode(self, password, salt):
        raise NotImplementedError("only for checking imported passwords; new ones use the default hasher")

    def verify(self, password, encoded):
        algorithm, php_hash = encoded.split("$", 1)
        if algorithm != self.algorithm or not php_hash.startswith(("$2y$", "$2a$", "$2b$")):
            return False
        php_hash = "$2b$" + php_hash[4:]  # same algorithm; PHP just labels it $2y$
        try:
            candidate = bcrypt.hashpw(password.encode(), php_hash.encode()).decode()
        except ValueError:
            return False
        return constant_time_compare(candidate, php_hash)

    def safe_summary(self, encoded):
        return {"algorithm": self.algorithm, "hash": mask_hash(encoded.split("$", 1)[1])}

    def must_update(self, encoded):
        return True

    def harden_runtime(self, password, encoded):
        pass
