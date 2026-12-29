"""Offline tests. The fake SDK exposes only three control-plane operations."""
import io
import json
import os
import unittest
from contextlib import redirect_stdout
from types import SimpleNamespace as Obj
from unittest.mock import patch

from linyuan.fc import suspend_timers as timers


MODELS = Obj(GetFunctionRequest=Obj, ListTriggersRequest=Obj, UpdateTriggerInput=Obj,
             UpdateTriggerRequest=Obj)


def timer(name, cron, **payload):
    cfg = dict(cronExpression=cron, enable=True, payload=json.dumps(payload),
               extra={"keep": "private field"})
    return Obj(trigger_name=name, trigger_id="id-" + name, qualifier="LATEST",
               trigger_type="timer", trigger_config=json.dumps(cfg))


class Fake:
    def __init__(self):
        self.function = Obj(function_name="fc-develop", function_id="function-1",
                            runtime="python3.10", handler="index.handler",
                            environment_variables={"GITHUB_TOKEN": "private credential",
                                                   "BILIBILI_COOKIES": "private cookie"})
        self.dispatch = timer("dispatch", "0 37 * * * *", triggerName="dispatch")
        self.observation = timer("experiment-observations", "0 47 * * * *",
                                 triggerName="experiment-observations",
                                 purpose="read_only_experiment_statistics")
        self.publish = timer("publish", "0 55 13 * * *", triggerName="publish-recovery",
                             purpose="last_chance_daily_four")
        self.pages = {None: [self.dispatch, Obj(trigger_name="other-business")],
                      "second": [self.observation, self.publish]}
        self.writes = []
        self.ignore = self.repeat = False

    def get_function_with_options(self, function, request, headers, runtime):
        assert function == "fc-develop" and request.qualifier == "LATEST"
        return Obj(body=self.function)

    def list_triggers_with_options(self, function, request, headers, runtime):
        assert function == "fc-develop"
        cursor = "second" if self.repeat or request.next_token is None else None
        return Obj(body=Obj(triggers=self.pages[request.next_token], next_token=cursor))

    def update_trigger_with_options(self, function, name, request, headers, runtime):
        assert function == "fc-develop" and set(vars(request.body)) == {"trigger_config"}
        t = next(item for page in self.pages.values() for item in page if item.trigger_name == name)
        assert json.loads(request.body.trigger_config) == dict(json.loads(t.trigger_config), enable=False)
        self.writes.append(name)
        if not self.ignore:
            t.trigger_config = request.body.trigger_config


class TestSuspend(unittest.TestCase):
    def setUp(self):
        self.sdk = Fake()

    def cli(self, *args):
        output = io.StringIO()
        with patch.dict(os.environ, {"GITHUB_REPOSITORY": timers.REPOSITORY}, clear=True), \
                patch.object(timers, "connect", return_value=(self.sdk, MODELS, None)), \
                redirect_stdout(output):
            status = timers.main(args)
        self.assertNotIn("private", output.getvalue())
        self.assertNotIn("other-business", output.getvalue())
        return status, json.loads(output.getvalue())

    def test_default_audit_reads_both_pages_without_writes(self):
        status, result = self.cli()
        self.assertEqual(status, 0)
        self.assertEqual(result["enabled_after"], {"publish": True, "dispatch": True,
                                                   "experiment-observations": True})
        self.assertEqual(self.sdk.writes, [])

    def test_apply_preserves_payload_extra_fields_and_is_idempotent(self):
        cfg = dict(json.loads(self.sdk.dispatch.trigger_config), enable=False)
        self.sdk.dispatch.trigger_config = json.dumps(cfg)
        for _ in range(2):
            status, result = self.cli("--apply")
            self.assertEqual(status, 0)
            self.assertFalse(any(result["enabled_after"].values()))
        self.assertEqual(self.sdk.writes, ["experiment-observations", "publish"])

    def test_known_legacy_daily_schedule(self):
        self.sdk.pages["second"][1] = timer("publish", "0 0 2,6,8,13 * * *", triggerName="publish")
        self.assertEqual(self.cli("--apply")[0], 0)
        self.assertEqual(len(self.sdk.writes), 3)

    def test_wrong_target(self):
        for key in ("GITHUB_REPOSITORY", "FC_REGION", "FC_FUNCTION_NAME"):
            env = {"GITHUB_REPOSITORY": timers.REPOSITORY, key: "other"}
            with self.assertRaises(timers.Refused):
                timers.check_target(env)

    def test_unverified_function_or_late_timer_blocks_all_updates(self):
        for obj, field, value in [
                ("function", "handler", "other.handler"), ("function", "environment_variables", {}),
                ("function", "function_name", "other"), ("function", "function_id", None),
                ("publish", "qualifier", "old"), ("publish", "trigger_type", "http"),
                ("publish", "trigger_id", "id-dispatch"), ("publish", "trigger_config", "bad")]:
            with self.subTest(field=field):
                self.sdk = Fake()
                setattr(getattr(self.sdk, obj), field, value)
                self.assertEqual(self.cli("--apply")[0], 1)
                self.assertFalse(self.sdk.writes)

    def test_unknown_payload_cron_or_ambiguous_enabled_value(self):
        for change in (dict(payload='{"triggerName":"private"}'), dict(enable="false"),
                       dict(cronExpression="0 0 0 * * *"), dict(payload='{"triggerName":"publish"}')):
            self.sdk = Fake()
            row = self.sdk.publish
            row.trigger_config = json.dumps(dict(json.loads(row.trigger_config), **change))
            self.assertEqual(self.cli("--apply")[0], 1)
            self.assertFalse(self.sdk.writes)

    def test_incomplete_duplicate_or_repeating_pages_fail_closed(self):
        for error in ("missing", "duplicate", "repeat"):
            self.sdk = Fake()
            if error == "missing":
                self.sdk.pages["second"].pop()
            elif error == "duplicate":
                self.sdk.pages["second"].append(self.sdk.dispatch)
            else:
                self.sdk.repeat = True
            self.assertEqual(self.cli("--apply")[0], 1)
            self.assertFalse(self.sdk.writes)

    def test_replacement_before_write_aborts(self):
        with patch.object(self.sdk, "get_function_with_options",
                          side_effect=[Obj(body=self.sdk.function),
                                       Obj(body=Obj(**dict(vars(self.sdk.function), function_id="new")))]):
            self.assertEqual(self.cli("--apply")[0], 1)
            self.assertFalse(self.sdk.writes)

    def test_readback_failure_stops_without_rollback(self):
        self.sdk.ignore = True
        status, result = self.cli("--apply")
        self.assertEqual(status, 1)
        self.assertIn("readback_mismatch", result["reason"])
        self.assertEqual(self.sdk.writes, ["dispatch"])

    def test_sdk_failure_never_prints_response(self):
        with patch.object(self.sdk, "update_trigger_with_options", side_effect=RuntimeError("private")):
            self.assertEqual(self.cli("--apply")[0], 1)
