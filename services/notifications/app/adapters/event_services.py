"""Map notification workflow operations to internal service HTTP endpoints."""


class HttpEventServices:
    def __init__(self, request):
        self.request = request

    def redact_order(self, order_id):
        return self.request("NOTIFICATIONS", f"/internal/orders/{order_id}/redact", {})

    def cancel_reminder(self, order_id):
        return self.request("NOTIFICATIONS", f"/internal/reminders/{order_id}/cancel", {})

    def get_order(self, order_id):
        return self.request("ORDERS", f"/internal/orders/{order_id}")

    def get_event(self, event_id):
        return self.request("AVAILABILITY", f"/internal/events/{event_id}")

    def get_user(self, user_id):
        return self.request("IDENTITY", f"/internal/users/{user_id}")

    def schedule_reminder(self, data):
        return self.request("NOTIFICATIONS", "/internal/reminders", data)

    def send_message(self, data):
        return self.request("NOTIFICATIONS", "/internal/messages", data)
