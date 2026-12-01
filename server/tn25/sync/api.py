"""Counter sync API (server mode): server CA, pairing and pull (FR-010, FR-011)."""

from __future__ import annotations

import base64
import hashlib
from pathlib import Path
from typing import Any

from django.conf import settings
from django.db import connection, transaction
from django.utils import timezone
from django.utils.translation import gettext as _
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import exceptions, serializers, status
from rest_framework.authentication import BaseAuthentication, get_authorization_header
from rest_framework.permissions import AllowAny, BasePermission
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.throttling import AnonRateThrottle
from rest_framework.views import APIView

from tn25.core import rls
from tn25.sync.models import DeviceToken, Pairing, digest, normalise_code
from tn25.sync.push import MAX_BATCH, Batch, RetryLaterError
from tn25.sync.records import pulled_models, to_record

MAX_PAGE = 500


def ca_fingerprint(pem: str) -> str:
    """Short fingerprint of a PEM certificate, for people to compare: ``7F3A-91C2-04BD``."""
    body = "".join(line for line in pem.strip().splitlines() if "-----" not in line)
    der = base64.b64decode(body)
    hexdigest = hashlib.sha256(der).hexdigest().upper()
    return "-".join(hexdigest[i : i + 4] for i in range(0, 12, 4))


def server_ca_pem() -> str | None:
    path = settings.TN25_SERVER_CA_FILE
    if not path:
        return None
    try:
        return Path(path).read_text(encoding="ascii")
    except OSError:
        return None


class DeviceAuthentication(BaseAuthentication):
    """``Authorization: Device <token>`` from a paired counter."""

    keyword = b"device"
    allow_revoked = False

    def authenticate(self, request: Request) -> tuple[Any, DeviceToken] | None:
        parts = get_authorization_header(request).split()
        if not parts or parts[0].lower() != self.keyword:
            return None
        if len(parts) != 2:
            raise exceptions.AuthenticationFailed(_("Invalid device token header."))
        with rls.bypass():
            token = (
                DeviceToken.objects.select_related("counter")
                .filter(token_hash=digest(parts[1].decode("ascii", "replace")))
                .first()
            )
            if token is None or not (token.is_active or self.allow_revoked):
                raise exceptions.AuthenticationFailed(_("Unknown or revoked device."))
            DeviceToken.objects.filter(pk=token.pk).update(last_seen_at=timezone.now())
        return (None, token)

    def authenticate_header(self, request: Request) -> str:
        return "Device"


class IsDevice(BasePermission):
    def has_permission(self, request: Request, view: Any) -> bool:
        return isinstance(request.auth, DeviceToken)


class PairingThrottle(AnonRateThrottle):
    scope = "pairing"


class CaView(APIView):
    """The server's certificate authority, fetched by a counter before it trusts the server.

    Public on purpose: it holds no secret. The owner compares its fingerprint with the one on
    the dashboard before the counter sends the pairing code.
    """

    authentication_classes: list[type[BaseAuthentication]] = []
    permission_classes = [AllowAny]

    @extend_schema(responses={200: dict, 404: None})
    def get(self, request: Request) -> Response:
        pem = server_ca_pem()
        if pem is None:
            return Response({"detail": _("This server uses a public certificate.")}, status=404)
        return Response({"pem": pem, "fingerprint": ca_fingerprint(pem)})


class PairSerializer(serializers.Serializer):  # type: ignore[type-arg]
    code = serializers.CharField(max_length=20)


class PairView(APIView):
    """Exchange a one-time pairing code for a device token (FR-010)."""

    authentication_classes: list[type[BaseAuthentication]] = []
    permission_classes = [AllowAny]
    throttle_classes = [PairingThrottle]

    @extend_schema(request=PairSerializer, responses={201: dict, 400: dict})
    def post(self, request: Request) -> Response:
        serializer = PairSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        code_hash = digest(normalise_code(serializer.validated_data["code"]))
        with rls.bypass(), transaction.atomic():
            pairing = (
                Pairing.objects.select_for_update()
                .select_related("counter")
                .filter(code_hash=code_hash)
                .first()
            )
            if pairing is None or not pairing.is_usable:
                return Response(
                    {"detail": _("This pairing code is wrong, used or expired.")},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            pairing.used_at = timezone.now()
            pairing.save(update_fields=["used_at", "updated_at"])
            raw = DeviceToken.new_token()
            DeviceToken.objects.create(
                business_id=pairing.business_id,
                counter=pairing.counter,
                token_hash=digest(raw),
            )
        return Response(
            {
                "token": raw,
                "business_id": str(pairing.business_id),
                "counter_id": str(pairing.counter_id),
                "counter_name": pairing.counter.name,
                "server_time": timezone.now().isoformat(),
            },
            status=status.HTTP_201_CREATED,
        )


class PullView(APIView):
    """Master data changed after ``cursor``, oldest first, in pages (FR-011)."""

    authentication_classes = [DeviceAuthentication]
    permission_classes = [IsDevice]

    @extend_schema(
        parameters=[
            OpenApiParameter("cursor", int, description="Last version the counter has"),
            OpenApiParameter("limit", int, description=f"Page size, at most {MAX_PAGE}"),
        ],
        responses={200: dict},
    )
    def get(self, request: Request) -> Response:
        try:
            cursor = int(request.query_params.get("cursor", "0"))
            limit = min(int(request.query_params.get("limit", str(MAX_PAGE))), MAX_PAGE)
        except ValueError as exc:
            raise exceptions.ValidationError({"cursor": _("must be a number")}) from exc
        if cursor < 0 or limit < 1:
            raise exceptions.ValidationError({"cursor": _("must not be negative")})
        token: DeviceToken = request.auth  # type: ignore[assignment]
        rows = changed_rows(token.business_id, cursor, limit)
        page, more = rows[:limit], len(rows) > limit
        records = [to_record(row) for row in page]
        return Response(
            {
                "records": records,
                "cursor": records[-1]["version"] if records else cursor,
                "more": more,
                "server_time": timezone.now().isoformat(),
            }
        )


def changed_rows(business_id: Any, cursor: int, limit: int) -> list[Any]:
    """Up to ``limit + 1`` rows newer than ``cursor``, all read from one snapshot.

    One snapshot for every model's query means an edit committed between two of them cannot
    be skipped by a cursor that jumps past it. Versions also commit in order (the business's
    clock row stays locked until commit), so nothing below the highest version seen is missing.
    """
    rows: list[Any] = []
    outermost = not connection.in_atomic_block  # tests run inside a transaction already
    with transaction.atomic():
        if outermost and connection.vendor == "postgresql":
            with connection.cursor() as db:
                db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        with rls.business_scope(business_id):
            for model in pulled_models():
                manager = model._default_manager
                scope = (
                    {"id": business_id}
                    if model._meta.label == "business.Business"
                    else {"business_id": business_id}
                )
                rows.extend(
                    manager.filter(version__gt=cursor, **scope).order_by("version")[: limit + 1]
                )
    rows.sort(key=lambda row: row.version)
    return rows


class PushAuthentication(DeviceAuthentication):
    """Also lets a revoked counter in, so bills queued before the revoke still arrive once."""

    allow_revoked = True


class PushView(APIView):
    """Counter-made rows from the outbox, each accepted exactly once (FR-012)."""

    authentication_classes = [PushAuthentication]
    permission_classes = [IsDevice]

    @extend_schema(request=dict, responses={200: dict, 400: dict})
    def post(self, request: Request) -> Response:
        entries = request.data.get("entries") if isinstance(request.data, dict) else None
        if not isinstance(entries, list):
            raise exceptions.ValidationError({"entries": _("must be a list")})
        if len(entries) > MAX_BATCH:
            raise exceptions.ValidationError(
                {"entries": _("at most %(count)d at a time") % {"count": MAX_BATCH}}
            )
        token: DeviceToken = request.auth  # type: ignore[assignment]
        batch = Batch(token)
        try:
            with rls.business_scope(token.business_id), transaction.atomic():
                results = [batch.result(entry) for entry in entries]
        except RetryLaterError:
            # Nothing of this batch is kept; the counter keeps it all and tries again later.
            return Response(
                {"detail": _("The server is busy. The counter will send these again.")},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )
        return Response({"results": results, "server_time": timezone.now().isoformat()})
