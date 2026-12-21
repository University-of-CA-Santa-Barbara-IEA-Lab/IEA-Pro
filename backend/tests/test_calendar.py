import unittest
from unittest.mock import Mock, patch

from googleapiclient.errors import HttpError

from app import calendar


class CalendarTests(unittest.TestCase):
    def test_rejects_naive_or_reversed_times_and_unknown_timezones(self):
        with self.assertRaisesRegex(ValueError, "UTC offset"):
            calendar._validated_interval("2026-09-22T12:00:00", "2026-09-22T13:00:00", "America/Chicago")
        with self.assertRaisesRegex(ValueError, "after start"):
            calendar._validated_interval("2026-09-22T13:00:00-05:00", "2026-09-22T12:00:00-05:00", "America/Chicago")
        with self.assertRaisesRegex(ValueError, "Unknown IANA timezone"):
            calendar._validated_interval("2026-09-22T12:00:00-05:00", "2026-09-22T13:00:00-05:00", "Mars/Olympus")

    def test_free_busy_keeps_permission_errors_unknown(self):
        service = Mock()
        service.freebusy.return_value.query.return_value.execute.return_value = {
            "timeMin": "2026-09-22T17:00:00Z",
            "timeMax": "2026-09-22T18:00:00Z",
            "calendars": {
                "primary": {"busy": []},
                "guest@example.com": {"errors": [{"reason": "notFound"}]},
            },
        }
        with patch.object(calendar, "_service", return_value=service):
            result = calendar.query_free_busy(
                "workspace", "2026-09-22T12:00:00-05:00", "2026-09-22T13:00:00-05:00",
                "America/Chicago", ["primary", "guest@example.com"],
            )
        self.assertTrue(result["calendars"][0]["available"])
        self.assertFalse(result["calendars"][1]["available"])
        self.assertFalse(result["all_available"])

    def test_event_creation_notifies_attendees_and_is_idempotent(self):
        service = Mock()
        service.events.return_value.insert.return_value.execute.return_value = {
            "id": "event-id", "status": "confirmed", "htmlLink": "https://calendar.google.com/event"
        }
        args = dict(
            summary="Yield review",
            start="2026-09-22T12:00:00-05:00",
            end="2026-09-22T13:00:00-05:00",
            timezone_name="America/Chicago",
            attendees=["guest@example.com"],
            description="Agenda",
            location="San Antonio, TX",
            idempotency_key="stable-request-key",
        )
        with patch.object(calendar, "_service", return_value=service):
            result = calendar.create_event("workspace", **args)
        self.assertTrue(result["created"])
        insert = service.events.return_value.insert
        self.assertEqual(insert.call_args.kwargs["sendUpdates"], "all")
        self.assertEqual(insert.call_args.kwargs["body"]["attendees"], [{"email": "guest@example.com"}])
        self.assertEqual(insert.call_args.kwargs["body"]["start"]["timeZone"], "America/Chicago")

        response = Mock(status=409, reason="Conflict")
        service.events.return_value.insert.return_value.execute.side_effect = HttpError(response, b'{}')
        service.events.return_value.get.return_value.execute.return_value = {"id": "event-id", "status": "confirmed"}
        with patch.object(calendar, "_service", return_value=service):
            duplicate = calendar.create_event("workspace", **args)
        self.assertFalse(duplicate["created"])
        self.assertTrue(duplicate["already_exists"])


if __name__ == "__main__":
    unittest.main()
