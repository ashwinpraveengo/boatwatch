"""Input validation: payload contracts, timestamp policy, fault commands, tokens."""

from datetime import timedelta

import jwt
import pytest
from pydantic import ValidationError

from app.auth.tokens import TokenError, TokenService
from app.config import Settings
from app.schemas import FaultCommand, IngestBatch
from app.sensors import BATTERY, GPS, MOTION, PayloadError, validate_payload
from app.services.ingest import check_timestamp
from tests.helpers import FROZEN_MOTION, at, battery_payload, gps_payload

SETTINGS = Settings(max_future_skew_s=2.0, max_reading_age_s=3600)


class TestPayload:
    def test_valid_payloads_pass_unchanged(self) -> None:
        assert validate_payload(MOTION, FROZEN_MOTION) == FROZEN_MOTION
        assert validate_payload(GPS, gps_payload(0))["satellites"] == 11

    @pytest.mark.parametrize(
        ("payload", "message"),
        [
            ({**battery_payload(50, 1), "soc_pct": float("nan")}, "must be finite"),
            ({**battery_payload(50, 1), "soc_pct": float("inf")}, "must be finite"),
            ({**battery_payload(50, 1), "soc_pct": 101.0}, "outside 0..100"),
            ({**battery_payload(50, 1), "soc_pct": "50"}, "must be a number"),
            ({**battery_payload(50, 1), "soc_pct": True}, "must be a number"),
            ({"soc_pct": 50.0}, "missing field(s)"),
            ({**battery_payload(50, 1), "colour": 1}, "unexpected field(s): colour"),
            ([1, 2, 3], "must be a JSON object"),
        ],
    )
    def test_bad_battery_payloads_are_rejected_with_a_reason(self, payload: object, message: str) -> None:
        with pytest.raises(PayloadError, match=message.replace("(", r"\(").replace(")", r"\)")):
            validate_payload(BATTERY, payload)

    def test_gps_out_of_range_and_fractional_satellites(self) -> None:
        with pytest.raises(PayloadError, match="lat=91"):
            validate_payload(GPS, {**gps_payload(0), "lat": 91.0})
        with pytest.raises(PayloadError, match="whole number"):
            validate_payload(GPS, {**gps_payload(0), "satellites": 7.5})


class TestTimestampPolicy:
    def test_small_clock_skew_is_tolerated(self) -> None:
        assert check_timestamp(at(1.9), at(0), SETTINGS) is None

    def test_future_timestamp_is_rejected_not_clamped(self) -> None:
        reason = check_timestamp(at(2.5), at(0), SETTINGS)
        assert reason is not None and "in the future" in reason

    def test_too_old_is_rejected(self) -> None:
        reason = check_timestamp(at(0), at(3601), SETTINGS)
        assert reason is not None and "older than" in reason

    def test_naive_timestamps_are_rejected_by_the_schema(self) -> None:
        with pytest.raises(ValidationError, match="timezone"):
            IngestBatch.model_validate(
                {
                    "session_id": "00000000-0000-0000-0000-000000000001",
                    "readings": [{"sensor_id": "gps", "seq": 0, "recorded_at": "2026-12-23T10:00:00", "payload": {}}],
                }
            )


class TestFaultCommand:
    @pytest.mark.parametrize(
        "body",
        [
            {"action": "start", "fault": "silent", "sensor": "gps"},
            {"action": "stop", "fault": "frozen", "sensor": "motion"},
            {"action": "start", "fault": "link_drop"},
            {"action": "reset"},
        ],
    )
    def test_valid(self, body: dict[str, str]) -> None:
        FaultCommand.model_validate(body)

    @pytest.mark.parametrize(
        ("body", "message"),
        [
            ({"action": "start", "fault": "silent"}, "needs a 'sensor'"),
            ({"action": "start", "fault": "link_drop", "sensor": "gps"}, "whole link"),
            ({"action": "start", "fault": "explode", "sensor": "gps"}, "silent"),
            ({"action": "start", "fault": "silent", "sensor": "radar"}, "gps"),
            ({"action": "pause", "fault": "silent", "sensor": "gps"}, "start"),
            ({"action": "start"}, "'fault' is required"),
            ({"action": "reset", "fault": "silent"}, "stops every fault"),
            ({"action": "start", "fault": "silent", "sensor": "gps", "extra": 1}, "Extra inputs"),
        ],
    )
    def test_invalid(self, body: dict[str, object], message: str) -> None:
        with pytest.raises(ValidationError, match=message):
            FaultCommand.model_validate(body)


class TestTokens:
    service = TokenService("x" * 40, ttl_s=3600)

    def test_round_trip(self) -> None:
        token, expires = self.service.issue(7, "operator", at(0))
        claims = self.service.verify(token, at(10))
        assert claims.user_id == 7
        assert claims.expires_at == expires

    def test_expired(self) -> None:
        token, _ = self.service.issue(7, "operator", at(0))
        with pytest.raises(TokenError, match="expired"):
            self.service.verify(token, at(0) + timedelta(seconds=3600))

    def test_tampered_signature_and_wrong_key(self) -> None:
        token, _ = self.service.issue(7, "operator", at(0))
        with pytest.raises(TokenError):
            self.service.verify(token[:-2] + ("AA" if token[-2:] != "AA" else "BB"), at(1))
        with pytest.raises(TokenError):
            TokenService("y" * 40, 3600).verify(token, at(1))

    def test_unsigned_alg_none_token_is_refused(self) -> None:
        forged = jwt.encode(
            {"sub": "1", "iss": "boatwatch", "iat": 0, "exp": 2**40, "role": "operator"},
            key=None,
            algorithm="none",
        )
        with pytest.raises(TokenError):
            self.service.verify(forged, at(1))
