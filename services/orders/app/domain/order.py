from dataclasses import dataclass
from enum import Enum
from typing import Any
from uuid import UUID


class OrderStatus(str, Enum):
    PENDING = "PENDING"
    CONFIRMED = "CONFIRMED"
    CANCELLING = "CANCELLING"
    CANCELLED = "CANCELLED"


@dataclass(frozen=True)
class OrderEvent:
    event_type: str
    schema_version: int
    data: dict[str, Any]


@dataclass
class Order:
    order_id: UUID
    attendee_id: UUID
    event_id: UUID
    ticket_type_id: UUID
    quantity: int
    status: OrderStatus

    @classmethod
    def create(
        cls,
        order_id: UUID,
        attendee_id: UUID,
        event_id: UUID,
        ticket_type_id: UUID,
        quantity: int,
    ) -> OrderEvent:
        if quantity <= 0:
            raise ValueError("Quantity must be greater than zero")

        return OrderEvent(
            event_type="OrderCreated",
            schema_version=1,
            data={
                "order_id": str(order_id),
                "attendee_id": str(attendee_id),
                "event_id": str(event_id),
                "ticket_type_id": str(ticket_type_id),
                "quantity": quantity,
            },
        )

    @classmethod
    def replay(cls, events: list[OrderEvent]) -> "Order":
        if not events:
            raise ValueError("Cannot rebuild an order without events")

        order: Order | None = None

        for event in events:
            if event.schema_version != 1:
                raise ValueError(
                    f"Unsupported event version: {event.schema_version}"
                )

            if event.event_type == "OrderCreated":
                if order is not None:
                    raise ValueError("Order was created more than once")

                quantity = event.data["quantity"]
                if not isinstance(quantity, int) or isinstance(quantity, bool) or quantity <= 0:
                    raise ValueError("Invalid order quantity")

                order = cls(
                    order_id=UUID(event.data["order_id"]),
                    attendee_id=UUID(event.data["attendee_id"]),
                    event_id=UUID(event.data["event_id"]),
                    ticket_type_id=UUID(event.data["ticket_type_id"]),
                    quantity=quantity,
                    status=OrderStatus.PENDING,
                )

            elif event.event_type in {"HoldAcquired", "PaymentStarted", "PaymentSucceeded", "PaymentDeclined", "TicketsIssued"}:
                if order is None or order.status != OrderStatus.PENDING:
                    raise ValueError("Order progress event outside a pending order")

            elif event.event_type == "OrderConfirmed":
                if order is None or order.status != OrderStatus.PENDING:
                    raise ValueError("Cannot confirm order in its current state")
                order.status = OrderStatus.CONFIRMED

            elif event.event_type == "CancellationRequested":
                if order is None or order.status != OrderStatus.CONFIRMED:
                    raise ValueError("Cannot request cancellation in current state")
                order.status = OrderStatus.CANCELLING

            elif event.event_type == "BookingCompensationStarted":
                if order is None or order.status != OrderStatus.PENDING:
                    raise ValueError("Cannot compensate order in current state")
                order.status = OrderStatus.CANCELLING

            elif event.event_type in {"TicketsCancelled", "RefundSucceeded"}:
                if order is None or order.status != OrderStatus.CANCELLING:
                    raise ValueError("Cancellation progress outside cancellation")

            elif event.event_type == "CancellationRejected":
                if order is None or order.status != OrderStatus.CANCELLING:
                    raise ValueError("Cannot reject cancellation in current state")
                order.status = OrderStatus.CONFIRMED

            elif event.event_type == "OrderCancelled":
                if order is None or order.status not in {OrderStatus.PENDING, OrderStatus.CANCELLING}:
                    raise ValueError("Cannot cancel order in its current state")
                order.status = OrderStatus.CANCELLED

            else:
                raise ValueError(f"Unknown event type: {event.event_type}")

        if order is None:
            raise ValueError("OrderCreated must be the first event")

        return order
