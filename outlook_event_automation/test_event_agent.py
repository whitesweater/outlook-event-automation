#!/usr/bin/env python3
"""Regression tests for calendar mutation and notification behavior."""

from __future__ import annotations

import json
import os
import subprocess
import unittest
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

import event_agent


class NotificationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.event = {
            "title": "行走非洲：城市治理观察分享会",
            "start_time": "2026-07-13T13:30:00+08:00",
            "end_time": "2026-07-13T15:00:00+08:00",
            "timezone": "Asia/Shanghai",
            "location": "图书馆3楼中庭",
            "description": "分享嘉宾将结合非洲城市化案例，介绍城市治理的演变、挑战与实地观察。",
            "organizer": "HKUST(GZ) UGODT",
            "confidence": 0.96,
            "reason": "邮件明确给出活动信息。",
            "source": "outlook",
            "source_email_id": "mail-1",
            "source_subject": "HKUST(GZ) Insights: Africa's Urbanization Evolution",
            "source_sender": "ugodt@hkust-gz.edu.cn",
            "source_received_at": "2026-07-10T08:00:00Z",
            "source_web_link": "https://outlook.example/mail/1",
        }

    def test_new_event_alert_explains_what_the_activity_is(self) -> None:
        alert = event_agent.build_new_event_alert(self.event, "created", "outlook")

        self.assertIn("- 活动说明：分享嘉宾将结合非洲城市化案例", alert["markdown"])

    def test_new_event_payload_includes_description(self) -> None:
        payload = event_agent.new_event_alert_payload(self.event, "created", "outlook")

        self.assertEqual(self.event["description"], payload["event"]["description"])

    def test_hermes_webhook_retries_connection_error_with_the_same_request_id(self) -> None:
        config = {
            "notifications": {
                "hermes_webhook_url": "https://hermes.example/webhook",
                "hermes_webhook_secret": "test-secret",
                "webhook_max_attempts": 2,
                "webhook_retry_seconds": 0,
            }
        }
        envelope = event_agent.notification_envelope(
            event_type="new_event",
            title="新活动已加入日历",
            markdown="测试通知",
            severity="info",
            payload={"event": {"title": "测试活动"}},
        )

        with mock.patch.object(
            event_agent,
            "http_post_json_bytes",
            side_effect=[event_agent.AgentError("Network error: connection reset"), (200, "ok")],
        ) as post:
            status, response = event_agent.send_hermes_webhook(config, envelope)

        self.assertEqual((200, "ok"), (status, response))
        self.assertEqual(2, post.call_count)
        first = post.call_args_list[0].kwargs
        second = post.call_args_list[1].kwargs
        self.assertEqual(first["body"], second["body"])
        self.assertEqual(
            first["headers"]["X-Request-ID"],
            second["headers"]["X-Request-ID"],
        )
        self.assertEqual(120, first["timeout"])
        self.assertEqual(120, second["timeout"])

    def test_hermes_webhook_rotates_request_id_after_definitive_http_502(self) -> None:
        config = {
            "notifications": {
                "hermes_webhook_url": "https://hermes.example/webhook",
                "hermes_webhook_secret": "test-secret",
                "webhook_max_attempts": 2,
                "webhook_retry_seconds": 0,
            }
        }
        envelope = event_agent.notification_envelope(
            event_type="new_event",
            title="新活动已加入日历",
            markdown="测试通知",
            severity="info",
            payload={"event": {"title": "测试活动"}},
        )

        with mock.patch.object(
            event_agent,
            "http_post_json_bytes",
            side_effect=[event_agent.AgentError("HTTP 502 from webhook"), (200, "ok")],
        ) as post:
            status, response = event_agent.send_hermes_webhook(config, envelope)

        self.assertEqual((200, "ok"), (status, response))
        self.assertEqual(2, post.call_count)
        first = post.call_args_list[0].kwargs
        second = post.call_args_list[1].kwargs
        self.assertEqual(first["body"], second["body"])
        self.assertNotEqual(
            first["headers"]["X-Request-ID"],
            second["headers"]["X-Request-ID"],
        )

    def test_notification_falls_back_after_definitive_hermes_delivery_failure(
        self,
    ) -> None:
        config = {
            "notifications": {
                "enabled": True,
                "notify_target": "hermes-webhook",
                "hermes_webhook_fallback_url": "https://hermes.example/fallback",
                "hermes_webhook_fallback_max_attempts": 1,
            }
        }

        with (
            mock.patch.object(
                event_agent,
                "send_hermes_webhook",
                side_effect=[
                    event_agent.AgentError("HTTP 502 from webhook"),
                    (200, "ok"),
                ],
            ) as send,
            mock.patch.object(event_agent, "mark_notification_success") as success,
            mock.patch.object(event_agent, "mark_notification_failure") as failure,
        ):
            sent = event_agent.send_notification(
                config,
                event_type="new_event",
                title="新活动已加入日历",
                markdown="测试通知",
                payload={},
            )

        self.assertTrue(sent)
        self.assertEqual(2, send.call_count)
        fallback_call = send.call_args_list[1]
        self.assertEqual(
            "https://hermes.example/fallback",
            fallback_call.kwargs["url_override"],
        )
        self.assertEqual("fallback", fallback_call.kwargs["request_id_scope"])
        self.assertEqual(1, fallback_call.kwargs["attempts_override"])
        success.assert_called_once_with("new_event")
        failure.assert_not_called()

    def test_fallback_route_uses_a_distinct_request_id(self) -> None:
        config = {
            "notifications": {
                "hermes_webhook_url": "https://hermes.example/webhook",
                "hermes_webhook_secret": "test-secret",
            }
        }
        envelope = event_agent.notification_envelope(
            event_type="new_event",
            title="新活动已加入日历",
            markdown="测试通知",
            severity="info",
            payload={},
        )

        with mock.patch.object(
            event_agent,
            "http_post_json_bytes",
            return_value=(200, "ok"),
        ) as post:
            event_agent.send_hermes_webhook(config, envelope)
            event_agent.send_hermes_webhook(
                config,
                envelope,
                url_override="https://hermes.example/fallback",
                request_id_scope="fallback",
                attempts_override=1,
            )

        primary = post.call_args_list[0].kwargs["headers"]["X-Request-ID"]
        fallback = post.call_args_list[1].kwargs["headers"]["X-Request-ID"]
        self.assertNotEqual(primary, fallback)

    def test_hermes_webhook_does_not_retry_unknown_timeout_result(self) -> None:
        config = {
            "notifications": {
                "hermes_webhook_url": "https://hermes.example/webhook",
                "hermes_webhook_secret": "test-secret",
                "webhook_max_attempts": 3,
                "webhook_retry_seconds": 0,
            }
        }
        envelope = event_agent.notification_envelope(
            event_type="new_event",
            title="新活动已加入日历",
            markdown="测试通知",
            severity="info",
            payload={},
        )

        with mock.patch.object(
            event_agent,
            "http_post_json_bytes",
            side_effect=TimeoutError("timed out"),
        ) as post:
            with self.assertRaises(TimeoutError):
                event_agent.send_hermes_webhook(config, envelope)

        self.assertEqual(1, post.call_count)

    def test_hermes_webhook_does_not_retry_non_transient_error(self) -> None:
        config = {
            "notifications": {
                "hermes_webhook_url": "https://hermes.example/webhook",
                "hermes_webhook_secret": "test-secret",
                "webhook_max_attempts": 3,
                "webhook_retry_seconds": 0,
            }
        }
        envelope = event_agent.notification_envelope(
            event_type="new_event",
            title="新活动已加入日历",
            markdown="测试通知",
            severity="info",
            payload={},
        )

        with mock.patch.object(
            event_agent,
            "http_post_json_bytes",
            side_effect=event_agent.AgentError("HTTP 401 from webhook"),
        ) as post:
            with self.assertRaises(event_agent.AgentError):
                event_agent.send_hermes_webhook(config, envelope)

        self.assertEqual(1, post.call_count)

    def test_retryable_notification_error_accepts_any_http_5xx(self) -> None:
        self.assertTrue(
            event_agent.is_retryable_notification_error(
                event_agent.AgentError("HTTP 507 from webhook"),
            )
        )


class HermesSkillSafetyTests(unittest.TestCase):
    @staticmethod
    def _fenced_code_blocks(markdown: str) -> list[str]:
        blocks: list[str] = []
        current: list[str] | None = None
        for line in markdown.splitlines():
            if line.startswith("```"):
                if current is None:
                    current = []
                else:
                    blocks.append("\n".join(current))
                    current = None
                continue
            if current is not None:
                current.append(line)
        return blocks

    def test_ascii_only_calendar_write_round_trips_chinese_payload(self) -> None:
        payload = {
            "confirmed": True,
            "title": "商汤科技面试｜大模型算法实习生-数据生产与文档解析",
            "start_time": "2026-07-14T15:00:00+08:00",
            "end_time": "2026-07-14T16:00:00+08:00",
            "timezone": "Asia/Shanghai",
            "location": "飞书视频面试",
            "description": "通过 Hermes 手动添加。",
        }
        encoded = json.dumps(payload, ensure_ascii=True, separators=(",", ":"))
        command = (
            "printf '%s\\n' '"
            + encoded
            + "' | /opt/hermes-agent/home/bin/outlook-mail-events create-event-json"
        )

        self.assertTrue(encoded.isascii())
        self.assertTrue(command.isascii())
        self.assertEqual(payload, json.loads(encoded))

    def test_helper_forwards_ascii_json_and_preserves_unicode_semantics(self) -> None:
        helper = (
            Path(__file__).parent
            / "integrations"
            / "hermes_templates"
            / "outlook-mail-events"
        )
        payload = {
            "confirmed": True,
            "title": "商汤科技面试",
            "start_time": "2026-07-14T15:00:00+08:00",
            "end_time": "2026-07-14T16:00:00+08:00",
            "timezone": "Asia/Shanghai",
        }
        encoded = json.dumps(payload, ensure_ascii=True, separators=(",", ":"))

        with TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            capture_body = tmp_path / "body.json"
            capture_args = tmp_path / "args.txt"
            fake_curl = tmp_path / "curl"
            fake_curl.write_text(
                "#!/bin/sh\n"
                "printf '%s\\n' \"$@\" > \"$CAPTURE_ARGS\"\n"
                "cat > \"$CAPTURE_BODY\"\n"
                "printf '%s\\n' '{\"ok\":true}'\n",
                encoding="utf-8",
            )
            fake_curl.chmod(0o700)
            env = dict(os.environ)
            env.update(
                {
                    "PATH": f"{tmp_path}:{env.get('PATH', '')}",
                    "OUTLOOK_AGENT_API_TOKEN": "test-token",
                    "OUTLOOK_AGENT_API_BASE": "http://127.0.0.1:8791",
                    "CAPTURE_BODY": str(capture_body),
                    "CAPTURE_ARGS": str(capture_args),
                }
            )

            result = subprocess.run(
                ["bash", str(helper), "create-event-json"],
                input=encoded,
                text=True,
                capture_output=True,
                check=False,
                env=env,
            )

            self.assertEqual(0, result.returncode, result.stderr)
            forwarded = capture_body.read_text(encoding="utf-8")
            args = capture_args.read_text(encoding="utf-8")

        self.assertTrue(forwarded.isascii())
        self.assertEqual(payload, json.loads(forwarded))
        self.assertIn("--data-binary", args)
        self.assertIn("@-", args)
        self.assertIn("http://127.0.0.1:8791/calendar-events", args)

    def test_skill_forbids_raw_unicode_heredocs_and_permanent_approval(self) -> None:
        integrations = Path(__file__).parent / "integrations"
        template = (
            integrations / "hermes_templates" / "outlook-mail-events.SKILL.md"
        ).read_text(encoding="utf-8")
        guide = (integrations / "hermes.md").read_text(encoding="utf-8")
        embedded_start = guide.index("````markdown\n") + len("````markdown\n")
        embedded_end = guide.index("\n````", embedded_start)
        embedded = guide[embedded_start:embedded_end]

        for source_name, skill in (("template", template), ("embedded", embedded)):
            with self.subTest(source=source_name):
                self.assertIn("ASCII-only JSON", skill)
                self.assertIn("\\uXXXX", skill)
                self.assertIn("printf '%s\\n'", skill)
                self.assertIn("Never place raw non-ASCII user content", skill)
                self.assertIn("never use base64", skill)
                self.assertIn("never ask the user", skill)
                self.assertIn("/approve always", skill)

    def test_every_skill_write_example_is_byte_for_byte_ascii(self) -> None:
        integrations = Path(__file__).parent / "integrations"
        template = (
            integrations / "hermes_templates" / "outlook-mail-events.SKILL.md"
        ).read_text(encoding="utf-8")
        guide = (integrations / "hermes.md").read_text(encoding="utf-8")
        outer_start = guide.index("````markdown\n")
        embedded_start = outer_start + len("````markdown\n")
        embedded_end = guide.index("\n````", embedded_start)
        embedded = guide[embedded_start:embedded_end]
        operator_guide = guide[:outer_start] + guide[embedded_end + len("\n````") :]

        policy = (
            "The complete terminal command for every create, update, or delete "
            "call MUST be byte-for-byte ASCII."
        )
        self.assertIn(policy, template)
        self.assertIn(policy, embedded)

        for source_name, skill in (
            ("template", template),
            ("embedded", embedded),
            ("operator guide", operator_guide),
        ):
            write_blocks = [
                block
                for block in self._fenced_code_blocks(skill)
                if any(
                    marker in block
                    for marker in (
                        '"confirmed"',
                        "create-event-json",
                        "update-event-json",
                        "delete-event-json",
                    )
                )
            ]
            self.assertTrue(write_blocks, f"{source_name} has no write examples")
            for block in write_blocks:
                self.assertTrue(
                    block.isascii(),
                    f"{source_name} contains raw non-ASCII in write example: {block!r}",
                )


class MailDigestTests(unittest.TestCase):
    @mock.patch.object(event_agent, "query_processed_events")
    def test_mail_digest_includes_informative_non_event_messages(
        self,
        query_events: mock.Mock,
    ) -> None:
        query_events.return_value = [
            {
                "source": "outlook",
                "source_email_id": "mail-ordinary",
                "status": "ignored",
                "title": "快手邀请您参加校园招聘内部推荐",
                "source_subject": "快手邀请您参加校园招聘内部推荐",
                "source_sender": "zhaopin@kuaishou.com",
                "source_received_at": "2026-07-10T10:53:37+00:00",
                "created_at": "2026-07-10T10:53:40+00:00",
                "description": (
                    "来源：outlook\n原始邮件 ID：mail-ordinary\n"
                    "发件人：zhaopin@kuaishou.com\n\n"
                    "邮件提供了 AIGC 视觉生成算法工程师岗位的内推链接和投递提醒。"
                ),
                "reason": (
                    "这是招聘内推通知，不是日历活动。详情见 "
                    "https://example.com/apply?token=ABCDEFGHIJKLMNOPQRSTUVWXYZ1234567890SECRET"
                ),
            },
            {
                "source": "outlook",
                "source_email_id": "mail-event",
                "status": "created",
                "title": "城市治理观察分享会",
                "source_subject": "城市治理观察分享会",
                "source_sender": "ugodt@hkust-gz.edu.cn",
                "source_received_at": "2026-07-10T08:37:37+00:00",
                "created_at": "2026-07-10T08:37:40+00:00",
                "description": "出访团队将分享非洲城市化与城市治理的实地观察。",
                "reason": "邮件明确给出活动时间和地点。",
            },
            {
                "source": "manual",
                "source_email_id": "manual-1",
                "status": "updated",
                "title": "手动日程",
                "description": "不属于收到的邮件。",
                "created_at": "2026-07-10T09:00:00+00:00",
            },
            {
                "source": "outlook",
                "source_email_id": "mail-old",
                "status": "ignored",
                "title": "较早邮件",
                "source_subject": "较早邮件",
                "source_sender": "old@example.com",
                "source_received_at": "2026-07-08T08:00:00+00:00",
                "created_at": "2026-07-10T11:00:00+00:00",
                "description": "这封邮件超过收信时间窗。",
                "reason": "普通通知。",
            },
            {
                "source": "outlook",
                "source_email_id": "mail-fallback-time",
                "status": "ignored",
                "title": "使用处理时间的邮件",
                "source_subject": "使用处理时间的邮件",
                "source_sender": "fallback@example.com",
                "source_received_at": "not-a-date",
                "created_at": "2026-07-10T11:30:00+00:00",
                "description": "收信时间损坏，回退到处理时间。",
                "reason": "普通通知。",
            },
            {
                "source": "outlook",
                "source_email_id": "mail-invalid-times",
                "status": "ignored",
                "title": "时间均无效的邮件",
                "source_subject": "时间均无效的邮件",
                "source_sender": "invalid@example.com",
                "source_received_at": "not-a-date",
                "created_at": "also-not-a-date",
                "description": "不应进入有界时间窗。",
                "reason": "普通通知。",
            },
        ]

        with mock.patch.object(
            event_agent,
            "utc_now",
            return_value=datetime(2026, 7, 10, 12, 0, tzinfo=timezone.utc),
        ):
            digest = event_agent.build_mail_digest({}, hours=24, limit=20)

        self.assertEqual("最近 24 小时邮件简报", digest["title"])
        self.assertIn("快手邀请您参加校园招聘内部推荐", digest["markdown"])
        self.assertIn("招聘内推通知", digest["markdown"])
        self.assertIn("城市治理观察分享会", digest["markdown"])
        self.assertNotIn("手动日程", digest["markdown"])
        self.assertNotIn("较早邮件", digest["markdown"])
        self.assertIn("使用处理时间的邮件", digest["markdown"])
        self.assertNotIn("not-a-date", digest["markdown"])
        self.assertNotIn("时间均无效的邮件", digest["markdown"])
        self.assertNotIn("原始邮件 ID", digest["markdown"])
        self.assertNotIn("https://example.com", digest["markdown"])
        self.assertNotIn("ABCDEFGHIJKLMNOPQRSTUVWXYZ1234567890SECRET", digest["markdown"])
        self.assertIn("[链接]", digest["markdown"])
        self.assertEqual(3, digest["payload"]["total_emails"])
        self.assertNotIn("source_email_id", digest["payload"]["emails"][0])
        fallback_item = next(
            item
            for item in digest["payload"]["emails"]
            if item["subject"] == "使用处理时间的邮件"
        )
        self.assertEqual("2026-07-10T11:30:00+00:00", fallback_item["received_at"])
        query_events.assert_called_once_with(24, None)

    @mock.patch.object(event_agent, "build_mail_digest")
    def test_mail_digest_api_route(self, build_digest: mock.Mock) -> None:
        build_digest.return_value = {"title": "邮件简报", "markdown": "内容", "payload": {}}

        status, payload = event_agent.handle_api_get(
            "/mail-digest",
            {"hours": "12", "limit": "9"},
            {"api": {"default_hours": 24, "default_limit": 20}},
        )

        self.assertEqual(200, status)
        self.assertEqual("邮件简报", payload["title"])
        build_digest.assert_called_once_with(mock.ANY, 12, 9)

    def test_mail_digest_scrubs_common_credentials_and_long_numbers(self) -> None:
        value = (
            "password=SuperSecret123! "
            "AWS key AKIAIOSFODNN7EXAMPLE "
            "token dGhpcy1pcy1hLTMyaW5nLWJhc2U2NC10b2tlbg== "
            "jwt eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.abcdefghijk "
            "phone 13800138000 card 6222021234567890"
        )

        scrubbed = event_agent.mail_digest_scrub_text(value, 1000)

        for secret in (
            "SuperSecret123",
            "AKIAIOSFODNN7EXAMPLE",
            "dGhpcy1pcy1hLTMyaW5nLWJhc2U2NC10b2tlbg",
            "eyJhbGciOiJIUzI1NiJ9",
            "13800138000",
            "6222021234567890",
        ):
            self.assertNotIn(secret, scrubbed)
        self.assertIn("[已脱敏凭据]", scrubbed)
        self.assertIn("[已脱敏 AWS Key]", scrubbed)
        self.assertIn("[已脱敏 JWT]", scrubbed)
        self.assertIn("[已脱敏长数字]", scrubbed)


class CalendarMutationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.config = {
            "microsoft": {
                "auth_mode": "device_code",
                "scopes": ["offline_access", "Mail.Read", "Calendars.ReadWrite"],
                "calendar_timezone": "China Standard Time",
            },
            "extraction": {"default_timezone": "Asia/Shanghai"},
            "api": {"allow_write_actions": True},
        }

    def test_update_payload_maps_supported_fields(self) -> None:
        payload = event_agent.outlook_event_update_payload(
            {
                "title": "修正后的活动",
                "start_time": "2026-07-13T19:30:00+08:00",
                "end_time": "2026-07-13T20:30:00+08:00",
                "timezone": "Asia/Shanghai",
                "location": "图书馆3楼中庭",
            },
            self.config,
        )

        self.assertEqual("修正后的活动", payload["subject"])
        self.assertEqual("2026-07-13T19:30:00", payload["start"]["dateTime"])
        self.assertEqual("China Standard Time", payload["start"]["timeZone"])
        self.assertEqual("图书馆3楼中庭", payload["location"]["displayName"])

    def test_explicit_event_timezone_overrides_configured_default_timezone(self) -> None:
        payload = event_agent.outlook_event_update_payload(
            {
                "start_time": "2026-07-13T19:30:00-04:00",
                "end_time": "2026-07-13T20:30:00-04:00",
                "timezone": "America/New_York",
            },
            self.config,
        )

        self.assertEqual("Eastern Standard Time", payload["start"]["timeZone"])

    def test_update_payload_rejects_empty_change(self) -> None:
        with self.assertRaises(event_agent.AgentError):
            event_agent.outlook_event_update_payload({}, self.config)

    def test_update_payload_requires_complete_time_window(self) -> None:
        with self.assertRaises(event_agent.AgentError):
            event_agent.outlook_event_update_payload(
                {"start_time": "2026-07-13T19:30:00+08:00"},
                self.config,
            )

    def test_write_scope_is_required_for_delegated_mutations(self) -> None:
        config = {"microsoft": {"auth_mode": "device_code", "scopes": ["Mail.Read"]}}

        with self.assertRaises(event_agent.AgentError):
            event_agent.require_microsoft_calendar_write_scope(config)

    def test_client_credentials_event_url_targets_configured_user(self) -> None:
        config = {
            "microsoft": {
                "auth_mode": "client_credentials",
                "user_id": "calendar.owner@example.com",
                "calendar_id": "calendar/id",
            }
        }

        url = event_agent.outlook_calendar_event_url(config, "event/id")

        self.assertEqual(
            "https://graph.microsoft.com/v1.0/users/calendar.owner%40example.com/"
            "calendars/calendar%2Fid/events/event%2Fid",
            url,
        )

    def test_api_update_requires_confirmation(self) -> None:
        status, payload = event_agent.handle_api_patch(
            "/calendar-events",
            {},
            self.config,
            {"event_id": "event-1", "start_time": "2026-07-13T19:30:00+08:00"},
        )

        self.assertEqual(400, status)
        self.assertEqual("confirmation_required", payload["error"])

    @mock.patch.object(event_agent, "update_outlook_calendar_event")
    def test_api_update_calls_outlook_after_confirmation(self, update_event: mock.Mock) -> None:
        update_event.return_value = {"ok": True, "action": "updated", "remote_event_id": "event-1"}

        status, payload = event_agent.handle_api_patch(
            "/calendar-events",
            {},
            self.config,
            {
                "confirmed": True,
                "event_id": "event-1",
                "start_time": "2026-07-13T19:30:00+08:00",
                "end_time": "2026-07-13T20:30:00+08:00",
            },
        )

        self.assertEqual(200, status)
        self.assertEqual("updated", payload["action"])
        update_event.assert_called_once()

    @mock.patch.object(event_agent, "delete_outlook_calendar_event")
    def test_api_delete_calls_outlook_after_confirmation(self, delete_event: mock.Mock) -> None:
        delete_event.return_value = {"ok": True, "action": "deleted", "remote_event_id": "event-1"}

        status, payload = event_agent.handle_api_delete(
            "/calendar-events",
            {},
            self.config,
            {"confirmed": True, "event_id": "event-1"},
        )

        self.assertEqual(200, status)
        self.assertEqual("deleted", payload["action"])
        delete_event.assert_called_once()

    @mock.patch.object(event_agent, "delete_outlook_calendar_event")
    def test_string_false_does_not_enable_calendar_writes(self, delete_event: mock.Mock) -> None:
        config = {**self.config, "api": {"allow_write_actions": "false"}}

        status, payload = event_agent.handle_api_delete(
            "/calendar-events",
            {},
            config,
            {"confirmed": True, "event_id": "event-1"},
        )

        self.assertEqual(403, status)
        self.assertEqual("write_not_allowed", payload["error"])
        delete_event.assert_not_called()

    @mock.patch.object(event_agent, "record_calendar_mutation", return_value=True)
    @mock.patch.object(event_agent, "http_json", return_value={"webLink": "https://outlook/event-1"})
    @mock.patch.object(event_agent, "refresh_microsoft_token", return_value="token")
    def test_update_uses_graph_patch(
        self,
        _refresh_token: mock.Mock,
        request: mock.Mock,
        _record_mutation: mock.Mock,
    ) -> None:
        result = event_agent.update_outlook_calendar_event(
            self.config,
            {"event_id": "event-1", "title": "修正后的活动"},
        )

        self.assertEqual("updated", result["action"])
        self.assertEqual("PATCH", request.call_args.args[0])
        self.assertTrue(request.call_args.args[1].endswith("/calendar/events/event-1"))

    @mock.patch.object(event_agent, "record_calendar_mutation", return_value=True)
    @mock.patch.object(event_agent, "http_json", return_value={})
    @mock.patch.object(event_agent, "refresh_microsoft_token", return_value="token")
    def test_delete_uses_graph_delete(
        self,
        _refresh_token: mock.Mock,
        request: mock.Mock,
        _record_mutation: mock.Mock,
    ) -> None:
        result = event_agent.delete_outlook_calendar_event(
            self.config,
            {"event_id": "event-1"},
        )

        self.assertEqual("deleted", result["action"])
        self.assertEqual("DELETE", request.call_args.args[0])
        self.assertTrue(request.call_args.args[1].endswith("/calendar/events/event-1"))

    def test_agenda_item_exposes_event_id_for_follow_up_mutations(self) -> None:
        item = event_agent.normalize_agenda_item(
            {
                "id": "event-1",
                "subject": "活动",
                "start": {"dateTime": "2026-07-13T19:30:00", "timeZone": "China Standard Time"},
                "end": {"dateTime": "2026-07-13T20:30:00", "timeZone": "China Standard Time"},
            },
            "Asia/Shanghai",
        )

        self.assertEqual("event-1", item["event_id"])

    def test_calendar_mutation_updates_local_audit_status(self) -> None:
        event = {
            "source": "manual",
            "source_email_id": "manual-1",
            "dedupe_key": "dedupe-1",
            "title": "原活动",
            "start_time": "2026-07-12T19:30:00+08:00",
        }
        with TemporaryDirectory() as tmp:
            data_dir = Path(tmp)
            with (
                mock.patch.object(event_agent, "DATA_DIR", data_dir),
                mock.patch.object(event_agent, "DB_PATH", data_dir / "events.sqlite3"),
            ):
                conn = event_agent.db()
                event_agent.record_event(conn, event, "outlook", "created", "event-1")
                conn.close()

                tracked = event_agent.record_calendar_mutation(
                    "event-1",
                    "updated",
                    {
                        "title": "修正后的活动",
                        "start_time": "2026-07-13T19:30:00+08:00",
                    },
                )

                conn = event_agent.db()
                row = conn.execute(
                    "SELECT status, title, start_time FROM processed_events WHERE remote_event_id = ?",
                    ("event-1",),
                ).fetchone()
                conn.close()

        self.assertTrue(tracked)
        self.assertEqual("updated", row["status"])
        self.assertEqual("修正后的活动", row["title"])
        self.assertEqual("2026-07-13T19:30:00+08:00", row["start_time"])


class ChangeNoticeTests(unittest.TestCase):
    def test_explicit_calendar_change_language_in_body_is_recognized(self) -> None:
        cases = [
            (
                "Schedule notice",
                "The event scheduled for July 13 has been canceled.",
                True,
                False,
            ),
            (
                "Planning notice",
                "The calendar invitation for July 14 was rescheduled.",
                False,
                True,
            ),
        ]
        for index, (subject, body_text, cancellation, change) in enumerate(cases):
            with self.subTest(body_text=body_text):
                message = event_agent.SourceMessage(
                    source="outlook",
                    message_id=f"body-calendar-change-{index}",
                    subject=subject,
                    sender="calendar@example.com",
                    received_at="2026-07-13T08:00:00Z",
                    body_text=body_text,
                )

                self.assertEqual(cancellation, event_agent.is_event_cancellation(message))
                self.assertEqual(change, event_agent.is_calendar_change_notice(message))

    def test_non_calendar_cancellation_and_reschedule_text_stay_non_events(self) -> None:
        cases = [
            (
                "Order update",
                "Your food delivery was canceled: a refund has been issued.",
            ),
            (
                "Weekly release newsletter",
                "The software release was rescheduled to the next sprint.",
            ),
        ]
        for index, (subject, body_text) in enumerate(cases):
            with self.subTest(subject=subject):
                message = event_agent.SourceMessage(
                    source="outlook",
                    message_id=f"non-calendar-{index}",
                    subject=subject,
                    sender="updates@example.com",
                    received_at="2026-07-13T08:00:00Z",
                    body_text=body_text,
                )
                extracted = {
                    "is_event": False,
                    "confidence": 0.2,
                    "title": subject,
                    "start_time": "",
                    "end_time": "",
                    "timezone": "Asia/Shanghai",
                    "location": "",
                    "description": "普通信息邮件。",
                    "organizer": "",
                    "requires_review": False,
                    "reason": "不是日历活动。",
                }

                normalized = event_agent.normalize_event(extracted, message, {"extraction": {}})

                self.assertFalse(normalized["is_event"])
                self.assertFalse(normalized["requires_review"])
                self.assertEqual("none", normalized["suggested_action"])

    def test_cancellation_is_sent_to_review_instead_of_ignored(self) -> None:
        message = event_agent.SourceMessage(
            source="outlook",
            message_id="cancel-1",
            subject="Canceled event: 城市治理观察分享会",
            sender="ugodt@hkust-gz.edu.cn",
            received_at="2026-07-10T08:00:00Z",
            body_text="The event scheduled for July 13 has been canceled.",
        )
        extracted = {
            "is_event": False,
            "confidence": 0.9,
            "title": "城市治理观察分享会",
            "start_time": "",
            "end_time": "",
            "timezone": "Asia/Shanghai",
            "location": "",
            "description": "活动取消通知。",
            "organizer": "UGODT",
            "requires_review": False,
            "reason": "邮件是取消通知。",
        }

        normalized = event_agent.normalize_event(extracted, message, {"extraction": {}})

        self.assertTrue(normalized["is_event"])
        self.assertTrue(normalized["requires_review"])
        self.assertEqual("delete", normalized["suggested_action"])
        alert = event_agent.build_new_event_alert(normalized, "needs_review", "outlook")
        self.assertEqual("calendar_change_needs_review", alert["event_type"])
        self.assertIn("确认是否删除日程", alert["markdown"])

    def test_recalled_email_does_not_suggest_deleting_calendar_event(self) -> None:
        message = event_agent.SourceMessage(
            source="outlook",
            message_id="recall-1",
            subject="Recall: 城市治理观察分享会",
            sender="ugodt@hkust-gz.edu.cn",
            received_at="2026-07-10T08:00:00Z",
            body_text="The sender would like to recall the message.",
        )
        extracted = {
            "is_event": False,
            "confidence": 0.5,
            "title": "城市治理观察分享会",
            "start_time": "",
            "end_time": "",
            "timezone": "Asia/Shanghai",
            "location": "",
            "description": "邮件撤回通知。",
            "organizer": "UGODT",
            "requires_review": False,
            "reason": "邮件被撤回。",
        }

        normalized = event_agent.normalize_event(extracted, message, {"extraction": {}})

        self.assertTrue(normalized["requires_review"])
        self.assertEqual("none", normalized["suggested_action"])

    def test_reschedule_notice_suggests_update(self) -> None:
        message = event_agent.SourceMessage(
            source="outlook",
            message_id="update-1",
            subject="Updated event: 城市治理观察分享会",
            sender="ugodt@hkust-gz.edu.cn",
            received_at="2026-07-10T08:00:00Z",
            body_text="The event has been rescheduled to July 13.",
        )
        extracted = {
            "is_event": True,
            "confidence": 0.95,
            "title": "城市治理观察分享会",
            "start_time": "2026-07-13T19:30:00+08:00",
            "end_time": "2026-07-13T20:30:00+08:00",
            "timezone": "Asia/Shanghai",
            "location": "图书馆3楼中庭",
            "description": "活动改期至 7 月 13 日。",
            "organizer": "UGODT",
            "requires_review": False,
            "reason": "邮件给出新的活动时间。",
        }

        normalized = event_agent.normalize_event(extracted, message, {"extraction": {}})

        self.assertTrue(normalized["requires_review"])
        self.assertEqual("update", normalized["suggested_action"])

    def test_common_outlook_change_subjects_are_recognized(self) -> None:
        cases = [
            ("Canceled: 城市治理观察分享会", "delete"),
            ("Cancelled: 城市治理观察分享会", "delete"),
            ("Updated: 城市治理观察分享会", "update"),
        ]
        for index, (subject, expected_action) in enumerate(cases):
            with self.subTest(subject=subject):
                message = event_agent.SourceMessage(
                    source="outlook",
                    message_id=f"change-{index}",
                    subject=subject,
                    sender="ugodt@hkust-gz.edu.cn",
                    received_at="2026-07-10T08:00:00Z",
                    body_text="Calendar notification.",
                )
                extracted = {
                    "is_event": False,
                    "confidence": 0.5,
                    "title": "城市治理观察分享会",
                    "start_time": "",
                    "end_time": "",
                    "timezone": "Asia/Shanghai",
                    "location": "",
                    "description": "日程通知。",
                    "organizer": "UGODT",
                    "requires_review": False,
                    "reason": "日程通知。",
                }

                normalized = event_agent.normalize_event(extracted, message, {"extraction": {}})

                self.assertTrue(normalized["requires_review"])
                self.assertEqual(expected_action, normalized["suggested_action"])


class SecurityBoundaryTests(unittest.TestCase):
    class Handler:
        def __init__(self, headers: dict[str, str] | None = None) -> None:
            self.headers = headers or {}

    def test_api_auth_rejects_requests_when_token_is_missing(self) -> None:
        handler = self.Handler({"Authorization": "Bearer attacker-controlled"})

        with mock.patch.dict(os.environ, {"OUTLOOK_AGENT_API_TOKEN": ""}):
            self.assertFalse(event_agent.check_api_auth(handler, {"api": {}}))

    def test_api_auth_rejects_incorrect_token_and_accepts_correct_token(self) -> None:
        config = {"api": {"token": "expected-token"}}

        with mock.patch.dict(os.environ, {"OUTLOOK_AGENT_API_TOKEN": ""}):
            self.assertFalse(
                event_agent.check_api_auth(
                    self.Handler({"Authorization": "Bearer wrong-token"}),
                    config,
                )
            )
            self.assertTrue(
                event_agent.check_api_auth(
                    self.Handler({"Authorization": "Bearer expected-token"}),
                    config,
                )
            )

    def test_oauth_callback_rejects_missing_or_mismatched_state(self) -> None:
        for result in ({"code": "auth-code"}, {"code": "auth-code", "state": "wrong"}):
            with self.subTest(result=result):
                with self.assertRaises(event_agent.AgentError):
                    event_agent.validate_microsoft_oauth_callback(result, "expected")

        self.assertEqual(
            "auth-code",
            event_agent.validate_microsoft_oauth_callback(
                {"code": "auth-code", "state": "expected"},
                "expected",
            ),
        )

    def test_health_payload_excludes_message_results_and_notification_errors(self) -> None:
        with TemporaryDirectory() as tmp:
            data_dir = Path(tmp)
            last_run_path = data_dir / "last_run.json"
            notification_path = data_dir / "notification_state.json"
            event_agent.save_json(
                last_run_path,
                {
                    "ran_at": datetime.now(timezone.utc).isoformat(),
                    "results": [
                        {
                            "action": "created",
                            "event": {
                                "source_body_text": "PRIVATE EMAIL BODY",
                                "source_email_id": "PRIVATE-ID",
                            },
                        }
                    ],
                },
            )
            event_agent.save_json(
                notification_path,
                {
                    "last_success": {"daily_digest": "2026-07-12T00:00:00+00:00"},
                    "last_failure": {
                        "fault": {
                            "at": "2026-07-12T00:00:00+00:00",
                            "error": "Authorization: Bearer PRIVATE-WEBHOOK-TOKEN",
                        }
                    },
                },
            )
            with (
                mock.patch.object(event_agent, "DATA_DIR", data_dir),
                mock.patch.object(event_agent, "NOTIFICATION_STATE_PATH", notification_path),
            ):
                report = event_agent.build_health_report({}, max_age_minutes=120)

        encoded = json.dumps(report["payload"], ensure_ascii=False)
        self.assertNotIn("PRIVATE EMAIL BODY", encoded)
        self.assertNotIn("PRIVATE-ID", encoded)
        self.assertNotIn("PRIVATE-WEBHOOK-TOKEN", encoded)
        self.assertEqual(1, report["payload"]["last_run"]["result_count"])
        self.assertEqual({"created": 1}, report["payload"]["last_run"]["actions"])

    def test_health_report_ignores_notification_failure_older_than_window(self) -> None:
        now = datetime(2026, 7, 13, 6, 0, tzinfo=timezone.utc)
        with TemporaryDirectory() as tmp:
            data_dir = Path(tmp)
            notification_path = data_dir / "notification_state.json"
            event_agent.save_json(
                data_dir / "last_run.json",
                {"ran_at": now.isoformat(), "results": [{"action": "skipped_seen"}]},
            )
            event_agent.save_json(
                notification_path,
                {
                    "last_failure": {
                        "new_event": {
                            "at": "2026-07-13T03:49:00+00:00",
                            "error": "timed out",
                        }
                    }
                },
            )
            with (
                mock.patch.object(event_agent, "DATA_DIR", data_dir),
                mock.patch.object(event_agent, "NOTIFICATION_STATE_PATH", notification_path),
                mock.patch.object(event_agent, "utc_now", return_value=now),
            ):
                report = event_agent.build_health_report({}, max_age_minutes=120)

        self.assertEqual("ok", report["severity"])
        self.assertEqual([], report["payload"]["issues"])
        self.assertIn("new_event", report["payload"]["notification_state"]["last_failure"])

    def test_health_report_keeps_recent_notification_failure_active(self) -> None:
        now = datetime(2026, 7, 13, 6, 0, tzinfo=timezone.utc)
        with TemporaryDirectory() as tmp:
            data_dir = Path(tmp)
            notification_path = data_dir / "notification_state.json"
            event_agent.save_json(
                data_dir / "last_run.json",
                {"ran_at": now.isoformat(), "results": []},
            )
            event_agent.save_json(
                notification_path,
                {
                    "last_failure": {
                        "new_event": {
                            "at": "2026-07-13T05:49:00+00:00",
                            "error": "timed out",
                        }
                    }
                },
            )
            with (
                mock.patch.object(event_agent, "DATA_DIR", data_dir),
                mock.patch.object(event_agent, "NOTIFICATION_STATE_PATH", notification_path),
                mock.patch.object(event_agent, "utc_now", return_value=now),
            ):
                report = event_agent.build_health_report({}, max_age_minutes=120)

        self.assertEqual("error", report["severity"])
        self.assertIn("通知 `new_event` 最近发送失败", report["markdown"])


class DailyAgendaScriptTests(unittest.TestCase):
    def test_daily_brief_uses_private_files_instead_of_process_arguments(self) -> None:
        script = (
            Path(__file__).parent
            / "integrations"
            / "hermes_templates"
            / "daily-outlook-agenda.sh"
        )
        script_text = script.read_text(encoding="utf-8")
        self.assertIn('python3 - "$agenda_file" "$mail_file"', script_text)
        self.assertNotIn('python3 - "$agenda_json" "$mail_json"', script_text)

        with TemporaryDirectory() as tmp:
            helper = Path(tmp) / "outlook-mail-events"
            helper.write_text(
                "#!/bin/sh\n"
                "case \"$1\" in\n"
                "  agenda) printf '%s\\n' '{\"markdown\":\"# 今日日程\"}' ;;\n"
                "  mail-digest) printf '%s\\n' '{\"markdown\":\"# 邮件简报\"}' ;;\n"
                "  *) exit 64 ;;\n"
                "esac\n",
                encoding="utf-8",
            )
            helper.chmod(0o700)
            env = dict(os.environ)
            env["OUTLOOK_MAIL_EVENTS_HELPER"] = str(helper)
            result = subprocess.run(
                ["bash", str(script)],
                check=False,
                capture_output=True,
                text=True,
                env=env,
            )

        self.assertEqual(0, result.returncode, result.stderr)
        self.assertIn("# 今日日程", result.stdout)
        self.assertIn("# 邮件简报", result.stdout)


class WatchdogScriptTests(unittest.TestCase):
    def run_watchdog(self, health_json: str) -> subprocess.CompletedProcess[str]:
        script = (
            Path(__file__).parent
            / "integrations"
            / "hermes_templates"
            / "hourly-outlook-health.sh"
        )
        with TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            systemctl = tmp_path / "systemctl"
            helper = tmp_path / "outlook-mail-events"
            systemctl.write_text("#!/bin/sh\nprintf 'active\\n'\n", encoding="utf-8")
            helper.write_text(
                "#!/bin/sh\nprintf '%s\\n' " + repr(health_json) + "\n",
                encoding="utf-8",
            )
            systemctl.chmod(0o700)
            helper.chmod(0o700)
            env = dict(os.environ)
            env["PATH"] = f"{tmp_path}:{env.get('PATH', '')}"
            env["OUTLOOK_MAIL_EVENTS_HELPER"] = str(helper)
            return subprocess.run(
                ["bash", str(script)],
                check=False,
                capture_output=True,
                text=True,
                env=env,
            )

    def test_watchdog_rejects_health_response_without_severity(self) -> None:
        result = self.run_watchdog("{}")

        self.assertEqual(0, result.returncode)
        self.assertIn("邮件日历服务健康检查异常", result.stdout)
        self.assertIn("health severity=missing", result.stdout)

    def test_watchdog_is_silent_only_for_explicit_ok_without_issues(self) -> None:
        result = self.run_watchdog(
            '{"severity":"ok","markdown":"healthy","payload":{"issues":[]}}'
        )

        self.assertEqual(0, result.returncode)
        self.assertEqual("", result.stdout)


if __name__ == "__main__":
    unittest.main()
