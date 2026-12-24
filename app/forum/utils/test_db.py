from django.db import close_old_connections, connection
from django.test import TransactionTestCase


class PersistentConnectionTest(TransactionTestCase):
    def test_reconnects_after_server_closed_the_connection(self):
        """A Postgres restart must not fail the next request"""
        with connection.cursor() as cursor:
            cursor.execute("SELECT pg_backend_pid()")
            pid = cursor.fetchone()[0]
        other = connection.copy()
        try:
            with other.cursor() as cursor:
                # wait up to 5s for the backend to exit
                cursor.execute("SELECT pg_terminate_backend(%s, 5000)", [pid])
        finally:
            other.close()

        close_old_connections()  # what Django runs when a request starts

        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
            self.assertEqual(cursor.fetchone(), (1,))
