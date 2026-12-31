import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
import threading
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import codex_receiver_session_start as hook
import paos
import paos_wakeup as wake


class SessionStartGuardTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.source = self.root / "source"
        self.registry = self.source / "private-data/project-registry/projects"
        self.registry.mkdir(parents=True)
        self.descriptor = {
            "schema": "paos-installation/v1",
            "configured": True,
            "source_root": str(self.source),
            "data_root": str(self.source / "private-data"),
            "rooter_home": "",
            "library_roots_config": str(self.root / "library-roots.json"),
            "path": str(self.root / "installation.json"),
        }
        self.environment = {"CODEX_THREAD_ID": "own-thread", "CODEX_APP_TOOLS_PIPE_PATH": "own-fixture-pipe"}
        self.event = {"hook_event_name": "SessionStart", "source": "resume", "session_id": "own-thread"}
        self.target = self.register("3002", "3002-s031")
        self.transport = self.source / "private-data/runtime-injection/codex-desktop/transport.json"
        publisher = patch.object(hook, "publish_current", return_value=self.transport)
        publisher.start()
        self.addCleanup(publisher.stop)

    def register(self, project_id, agent_id, thread="own-thread"):
        root = self.root / project_id
        (root / "Workstations" / agent_id).mkdir(parents=True)
        contact = self.source / "private-data/contact/native-targets.json"
        contact.parent.mkdir(parents=True, exist_ok=True)
        target = {"runtime": "codex", "session_id": thread, "stop_file": str(root / "STOP"),
                  "extension": {"receiver_runtime_file": str(root / "receiver/runtime.json"),
                                "windows_python": str(root / "registered-python.exe"),
                                "execution_environment": "windows"}}
        store = json.loads(contact.read_text(encoding="utf-8")) if contact.exists() else {}
        store[agent_id] = target
        contact.write_text(json.dumps(store), encoding="utf-8")
        (self.registry / f"{project_id}.json").write_text(json.dumps({
            "schema": "paos-project-registry/v1", "id": project_id,
            "root_path": str(root), "homes": [agent_id],
            "coordinator_home_id": agent_id}), encoding="utf-8")
        Path(self.descriptor["path"]).write_text(json.dumps(self.descriptor), encoding="utf-8")
        return target

    def child_environment(self, launch, *, automatic=True):
        child = launch.call_args.kwargs["env"].copy()
        if automatic:
            self.assertRegex(child.pop(hook.READY_EVENT), r"^Local\\PAOE\.Codex\.[a-f0-9]{32}$")
        else:
            self.assertNotIn(hook.READY_EVENT, child)
        return child

    def prepare(self, event=None, *, manual=False, cli=False):
        # These tests isolate target selection and the child command line.
        # test_receiver_ready and test_codex_selected_hook use real kernel events.
        def ready(process, handle, runtime, stop, env, owner):
            self.assertIn(hook.READY_EVENT, env)
            self.assertEqual(process.pid, 123)
            return f"receiver_prepare_ready: {owner} PID {process.pid}"
        Path(self.descriptor["path"]).write_text(json.dumps(self.descriptor), encoding="utf-8")
        with patch.object(hook, "os", SimpleNamespace(name="nt", environ=self.environment)), \
             patch.object(hook, "load_installation_descriptor", return_value=self.descriptor), \
             patch.object(hook.subprocess, "CREATE_NO_WINDOW", 0x08000000, create=True), \
             patch.object(hook.subprocess, "CREATE_BREAKAWAY_FROM_JOB", 0x01000000, create=True), \
             patch.object(hook, "_automatic_start", side_effect=ready), \
             patch.object(hook, "startup_event"), \
             patch.object(hook.subprocess, "Popen", return_value=SimpleNamespace(pid=123)) as launch:
            if cli:
                args = paos.build_parser().parse_args(["wake", "prepare-current"])
                result = paos.execute_wake(args, object(), Path(self.descriptor["path"]))
            else:
                result = hook.prepare_current() if manual else hook.prepare(event or self.event)
            return result, launch

    def test_cli_prepares_registered_owner_without_project_or_target_arguments(self):
        result, launch = self.prepare(cli=True)
        self.assertTrue(result["ok"])
        self.assertIn("receiver_prepare_started: 3002-s031", result["systemMessage"])
        self.assertFalse(result["reminder_sent"])
        launch.assert_called_once()
        self.assertEqual(launch.call_args.args[0][0], self.target["extension"]["windows_python"])

    def test_cli_rooter_needs_no_project_route(self):
        self.register_rooter()
        self.environment["CODEX_THREAD_ID"] = "rooter-thread"
        result, launch = self.prepare(cli=True)
        self.assertTrue(result["ok"])
        self.assertIn("receiver_prepare_started: rooter-001", result["systemMessage"])
        launch.assert_called_once()

    def test_cli_missing_owner_environment_is_not_success(self):
        self.environment = {}
        result, launch = self.prepare(cli=True)
        self.assertFalse(result["ok"])
        self.assertIn("original_desktop_environment_missing", result["systemMessage"])
        launch.assert_not_called()

    def test_resume_cannot_prepare_a_different_home(self):
        own, _ = hook.registered_target('own-thread', self.descriptor)
        other = {**own, 'home_id': 'another-home'}
        with patch.object(hook, 'os', SimpleNamespace(name='nt', environ=self.environment)), \
             patch.object(hook.subprocess, 'Popen') as launch:
            result = paos._prepare_resume_receiver(Path(self.descriptor['path']), other)
        self.assertFalse(result['ok'])
        self.assertIn('resume_target_not_owner', result['systemMessage'])
        launch.assert_not_called()

    def test_cli_stop_preserves_registration_and_does_not_start(self):
        stop = Path(self.target["stop_file"])
        stop.write_text("Human STOP", encoding="utf-8")
        contact = self.source / "private-data/contact/native-targets.json"
        original = contact.read_bytes()
        result, launch = self.prepare(cli=True)
        self.assertFalse(result["ok"])
        self.assertIn("original_STOP_present", result["systemMessage"])
        launch.assert_not_called()
        self.assertEqual(contact.read_bytes(), original)
        self.assertEqual(stop.read_text(encoding="utf-8"), "Human STOP")

    def register_rooter(self, thread="rooter-thread", directory="rooter-001"):
        root = self.root / directory
        root.mkdir(parents=True, exist_ok=True)
        contact = self.source / "private-data/contact/native-targets.json"
        contact.parent.mkdir(parents=True, exist_ok=True)
        target = {"runtime": "codex", "session_id": thread, "stop_file": str(root / "STOP"),
                  "extension": {"receiver_runtime_file": str(root / "runtime.json"),
                                "windows_python": str(root / "python.exe"),
                                "execution_environment": "windows"}}
        store = json.loads(contact.read_text(encoding="utf-8")) if contact.exists() else {}
        store["rooter-001"] = target
        contact.write_text(json.dumps(store), encoding="utf-8")
        self.descriptor["rooter_home"] = str(root)
        Path(self.descriptor["path"]).write_text(json.dumps(self.descriptor), encoding="utf-8")
        return target

    def test_rooter_identity_does_not_depend_on_directory_name(self):
        self.register_rooter(directory="中文 Rooter")
        self.environment["CODEX_THREAD_ID"] = "rooter-thread"
        result, launch = self.prepare(manual=True)
        self.assertIn("receiver_prepare_started: rooter-001", result)
        launch.assert_called_once()

    def test_rooter_prepares_without_a_project_registry_directory(self):
        self.register_rooter()
        (self.registry / "3002.json").unlink()
        self.registry.rmdir()
        self.environment["CODEX_THREAD_ID"] = "rooter-thread"
        result, launch = self.prepare(manual=True)
        self.assertIn("receiver_prepare_started: rooter-001", result)
        launch.assert_called_once()

    def test_registered_rooter_uses_own_home_contact_and_normal_prepare(self):
        target = self.register_rooter()
        self.environment["CODEX_THREAD_ID"] = "rooter-thread"
        with patch.object(hook, "rooter_home", wraps=hook.rooter_home) as validate:
            result, launch = self.prepare({**self.event, "session_id": "rooter-thread"})
        self.assertIn("receiver_prepare_ready: rooter-001", result)
        validate.assert_called_once_with(home_path=self.root / "rooter-001", home_id="rooter-001")
        launch.assert_called_once()
        argv = launch.call_args.args[0]
        self.assertEqual(argv[0], target["extension"]["windows_python"])
        self.assertEqual(argv[-3:], [target["extension"]["receiver_runtime_file"], "--stop-file", target["stop_file"]])
        self.assertFalse((self.root / "rooter-001/Workstations").exists())

    def test_project_rooter_duplicate_thread_is_ambiguous(self):
        self.register_rooter("own-thread")
        with self.assertRaisesRegex(ValueError, "contact_thread_ambiguous"):
            self.prepare()

    @unittest.skipUnless(os.name == "nt", "Windows default Contact registration")
    def test_normal_bind_completes_contact_before_owner_prepare(self):
        contact = self.source / "private-data/contact/native-targets.json"
        bare = {"runtime": "codex", "session_id": "own-thread", "stop_file": self.target["stop_file"]}
        colleague = {"runtime": "opencode", "session_id": "colleague-thread"}
        contact.write_text(json.dumps({"3002-s031": bare, "3002-s032": colleague}), encoding="utf-8")
        with patch.object(Path, "home", return_value=self.root), patch.object(wake, "os", SimpleNamespace(name="nt")):
            wake.bind_wakeup(installation_path=self.descriptor["path"], root=self.root / "3002", project_id="3002", agent_id="3002-s031",
                             native_session_id="own-thread", runtime_id="codex-desktop", driver_name="codex")
        before = contact.read_bytes()
        result, launch = self.prepare(manual=True)
        value = json.loads(contact.read_text(encoding="utf-8"))
        self.assertIn("receiver_prepare_started: 3002-s031", result)
        self.assertEqual(value["3002-s032"], colleague)
        own = value["3002-s031"]
        self.assertEqual(own["session_id"], bare["session_id"])
        self.assertEqual(own["stop_file"], bare["stop_file"])
        self.assertEqual(own["extension"]["execution_environment"], "windows")
        self.assertEqual(own["extension"]["receiver_runtime_file"],
                         str(self.root / ".paos/runtime-injection/codex-self/3002-s031/runtime.json"))
        self.assertEqual(launch.call_args.args[0][0], sys.executable)
        self.assertEqual(contact.read_bytes(), before)

    def test_stopped_bare_contact_does_not_register_or_launch(self):
        contact = self.source / "private-data/contact/native-targets.json"
        bare = {"runtime": "codex", "session_id": "own-thread", "stop_file": self.target["stop_file"]}
        contact.write_text(json.dumps({"3002-s031": bare}), encoding="utf-8")
        before = contact.read_bytes()
        Path(bare["stop_file"]).touch()
        with self.assertRaisesRegex(ValueError, "receiver_binding_incomplete"), patch.object(hook.subprocess, "Popen") as launch:
            self.prepare()
        self.assertEqual(contact.read_bytes(), before)
        launch.assert_not_called()

    def test_incomplete_rooter_is_not_silently_registered_during_resume(self):
        self.register_rooter("own-thread")
        contact = self.source / "private-data/contact/native-targets.json"
        contact.write_text(json.dumps({"rooter-001": {"runtime": "codex", "session_id": "own-thread"}}), encoding="utf-8")
        # This fixture must have only one matching Home, like the real Owner.
        self.environment["CODEX_THREAD_ID"] = "rooter-only"
        value = json.loads(contact.read_text(encoding="utf-8"))
        value["rooter-001"]["session_id"] = "rooter-only"
        contact.write_text(json.dumps(value), encoding="utf-8")
        before = contact.read_bytes()
        with self.assertRaisesRegex(ValueError, "receiver_binding_incomplete"):
            self.prepare({**self.event, "session_id": "rooter-only"})
        self.assertEqual(contact.read_bytes(), before)

    @unittest.skipUnless(os.name == "nt", "Windows default Contact registration")
    def test_two_registered_owners_resume_concurrently_without_contact_writes(self):
        project = self.root / "3002"
        (project / "Workstations/3002-s032").mkdir()
        registry = self.registry / "3002.json"
        value = json.loads(registry.read_text(encoding="utf-8"))
        value["homes"].append("3002-s032")
        registry.write_text(json.dumps(value), encoding="utf-8")
        with patch.object(Path, "home", return_value=self.root), patch.object(wake, "os", SimpleNamespace(name="nt")):
            for agent, thread in (("3002-s031", "own-thread"), ("3002-s032", "peer-thread")):
                wake.bind_wakeup(installation_path=self.descriptor["path"], root=project, project_id="3002", agent_id=agent,
                                 native_session_id=thread, runtime_id="codex-desktop", driver_name="codex")
        contact = self.source / "private-data/contact/native-targets.json"
        original = contact.read_bytes()
        context = threading.local()
        barrier = threading.Barrier(2)
        class Environment:
            def keys(self):
                return ("CODEX_THREAD_ID", "CODEX_APP_TOOLS_PIPE_PATH")
            def __getitem__(self, key):
                return self.get(key)
            def get(self, key, default=None):
                return context.thread if key == "CODEX_THREAD_ID" else "fixture-pipe" if key == "CODEX_APP_TOOLS_PIPE_PATH" else default
        def launch(*args, **kwargs):
            barrier.wait(timeout=5)
            return SimpleNamespace(pid=123)
        def resume(thread):
            context.thread = thread
            return hook.prepare_current()
        with patch.object(hook, "os", SimpleNamespace(name="nt", environ=Environment())), \
             patch.object(hook, "load_installation_descriptor", return_value=self.descriptor), \
             patch.object(hook.subprocess, "CREATE_NO_WINDOW", 0x08000000, create=True), \
             patch.object(hook.subprocess, "CREATE_BREAKAWAY_FROM_JOB", 0x01000000, create=True), \
             patch.object(hook.subprocess, "Popen", side_effect=launch) as launches, \
             ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(resume, ("own-thread", "peer-thread")))
        self.assertEqual(launches.call_count, 2)
        self.assertTrue(all("receiver_prepare_started" in result for result in results))
        self.assertEqual(contact.read_bytes(), original)

    @unittest.skipUnless(os.name == "nt", "Windows receiver preparation")
    def test_two_resume_hooks_share_one_cold_start(self):
        runtime = Path(self.target["extension"]["receiver_runtime_file"])
        both = threading.Barrier(2)
        duplicate = threading.Event()

        def publish(*args):
            both.wait(timeout=5)
            return self.transport

        def launch(*args, **kwargs):
            if launch_mock.call_count > 1:
                duplicate.set()
            return SimpleNamespace(pid=123)

        def ready(process, handle, path, stop, env, owner):
            # Hold publication open so an unguarded second Hook can launch.
            duplicate.wait(0.5)
            path.write_text("published", encoding="utf-8")
            return "receiver_prepare_ready: fixture PID 123"

        with (
            patch.object(hook, "os", SimpleNamespace(name="nt", environ=self.environment)),
            patch.object(hook, "load_installation_descriptor", return_value=self.descriptor),
            patch.object(hook, "publish_current", side_effect=publish),
            patch.object(hook, "startup_event"),
            patch.object(hook, "_automatic_start", side_effect=ready),
            patch.object(hook, "reusable_owned_runtime", return_value=123) as reuse,
            patch.object(hook.subprocess, "Popen", side_effect=launch) as launch_mock,
            ThreadPoolExecutor(max_workers=2) as pool,
        ):
            results = list(pool.map(hook.prepare, (self.event, self.event)))
        launch_mock.assert_called_once()
        reuse.assert_called_once()
        self.assertEqual(runtime.read_text(encoding="utf-8"), "published")
        self.assertCountEqual([r.split(":")[0] for r in results],
                              ["receiver_prepare_ready", "receiver_prepare_reused"])

    def test_non_windows_bind_without_receiver_config_rejects_without_writing(self):
        contact = self.source / "private-data/contact/native-targets.json"
        original = contact.read_bytes()
        with patch.object(wake, "os", SimpleNamespace(name="posix")), self.assertRaises(wake.WakeProblem):
            wake.bind_wakeup(installation_path=self.descriptor["path"], root=self.root / "3002", project_id="3002", agent_id="3002-s099",
                             native_session_id="new-thread", runtime_id="codex-desktop", driver_name="codex")
        self.assertEqual(contact.read_bytes(), original)

    def test_non_windows_bind_uses_explicit_windows_configuration(self):
        config = {"extension": {"receiver_runtime_file": "C:/PAOS/receiver/runtime.json",
                                "windows_python": "C:/Python/python.exe"}}
        with patch.object(wake, "os", SimpleNamespace(name="posix")):
            result = wake.bind_wakeup(installation_path=self.descriptor["path"], root=self.root / "3002", project_id="3002", agent_id="3002-s099",
                                      native_session_id="new-thread", runtime_id="codex-desktop", driver_name="codex",
                                      driver_config=config)
        self.assertEqual(result["target"]["extension"]["execution_environment"], "windows")
        self.assertEqual(result["target"]["stop_file"], "C:\\PAOS\\receiver\\STOP")

    def test_invalid_windows_receiver_config_does_not_write_contact(self):
        contact = self.source / "private-data/contact/native-targets.json"
        original = contact.read_bytes()
        with patch.object(wake, "os", SimpleNamespace(name="posix")), self.assertRaises(wake.WakeProblem):
            wake.bind_wakeup(installation_path=self.descriptor["path"], root=self.root / "3002", project_id="3002", agent_id="3002-s099",
                             native_session_id="new-thread", runtime_id="codex-desktop", driver_name="codex",
                             driver_config={"extension": {"receiver_runtime_file": "relative/runtime.json",
                                                          "windows_python": "C:/Python/python.exe"}})
        self.assertEqual(contact.read_bytes(), original)

    def test_unregistered_rooter_directory_is_not_discovered(self):
        self.register_rooter()
        del self.descriptor["rooter_home"]
        with self.assertRaisesRegex(ValueError, "contact_thread_not_registered"):
            hook.registered_target("rooter-thread", self.descriptor)

    def test_rooter_stop_and_environment_guards_prevent_launch(self):
        target = self.register_rooter()
        self.environment["CODEX_THREAD_ID"] = "rooter-thread"
        event = {**self.event, "session_id": "rooter-thread"}
        Path(target["stop_file"]).touch()
        result, launch = self.prepare(event)
        self.assertIn("original_STOP_present", result)
        launch.assert_not_called()
        self.environment.pop("CODEX_APP_TOOLS_PIPE_PATH")
        result, launch = self.prepare(event)
        self.assertIn("original_desktop_environment_missing", result)
        launch.assert_not_called()

    def test_rooter_different_event_thread_never_selects_registered_contact(self):
        self.register_rooter()
        with patch.object(hook, "registered_target") as lookup:
            result, launch = self.prepare({**self.event, "session_id": "rooter-thread"})
        self.assertIn("event_thread_mismatch", result)
        lookup.assert_not_called()
        launch.assert_not_called()

    def test_unique_registered_home_uses_original_locators_and_inherited_environment(self):
        runtime = Path(self.target["extension"]["receiver_runtime_file"])
        runtime.parent.mkdir()
        runtime.write_text("existing grant evidence", encoding="utf-8")
        with patch.object(hook, "reusable_owned_runtime", return_value=None):
            result, launch = self.prepare()
        self.assertIn("receiver_prepare_ready: 3002-s031 PID 123", result)
        launch.assert_called_once()
        args, kwargs = launch.call_args
        self.assertEqual(args[0], [self.target["extension"]["windows_python"], "-X", "utf8", "-B", "-m",
            "wakeup_native.codex_receiver", "--runtime-file", str(runtime), "--stop-file", self.target["stop_file"]])
        self.assertEqual(kwargs["cwd"], self.source / "scripts")
        self.assertEqual(kwargs["creationflags"], 0x09000000)
        self.assertEqual(self.child_environment(launch), {**self.environment, hook.TRANSPORT_ENV: str(self.transport)})
        self.assertNotIn("own-fixture-pipe", str(args))
        self.assertEqual(runtime.read_text(encoding="utf-8"), "existing grant evidence")

    def test_manual_and_session_start_use_the_same_owner_launch(self):
        with patch.object(hook, "registered_target", wraps=hook.registered_target) as lookup:
            automatic, automatic_launch = self.prepare()
            manual, manual_launch = self.prepare(manual=True)
        self.assertIn("receiver_prepare_ready:", automatic)
        self.assertIn("receiver_prepare_started:", manual)
        self.assertEqual(automatic_launch.call_args.args, manual_launch.call_args.args)
        for launch in (automatic_launch, manual_launch):
            launch.assert_called_once()
            self.assertEqual(launch.call_args.kwargs["creationflags"], 0x09000000)
            self.assertEqual(launch.call_args.kwargs["cwd"], self.source / "scripts")
            self.assertEqual(launch.call_args.kwargs["stdin"], subprocess.DEVNULL)
            self.assertEqual(self.child_environment(launch, automatic=launch is automatic_launch),
                         {**self.environment, hook.TRANSPORT_ENV: str(self.transport)})
        self.assertEqual([call.args[0] for call in lookup.call_args_list], ["own-thread", "own-thread"])

    def test_manual_guards_environment_stop_and_ambiguous_owner(self):
        for field in self.environment.copy():
            with self.subTest(field=field):
                value = self.environment.pop(field)
                with patch.object(hook, "registered_target") as lookup:
                    result, launch = self.prepare(manual=True)
                self.assertIn("original_desktop_environment_missing", result)
                lookup.assert_not_called()
                launch.assert_not_called()
                self.environment[field] = value
        stop = Path(self.target["stop_file"])
        stop.touch()
        result, launch = self.prepare(manual=True)
        self.assertIn("original_STOP_present", result)
        launch.assert_not_called()
        stop.unlink()
        self.register_rooter("own-thread")
        with self.assertRaisesRegex(ValueError, "contact_thread_ambiguous"):
            self.prepare(manual=True)

    def test_manual_rooter_uses_its_original_registered_home(self):
        target = self.register_rooter()
        self.environment["CODEX_THREAD_ID"] = "rooter-thread"
        result, launch = self.prepare(manual=True)
        self.assertIn("receiver_prepare_started: rooter-001", result)
        self.assertEqual(launch.call_args.args[0][0], target["extension"]["windows_python"])
        self.assertEqual(launch.call_args.args[0][-3:],
                         [target["extension"]["receiver_runtime_file"], "--stop-file", target["stop_file"]])
        self.assertFalse((self.root / "rooter-001/Workstations").exists())

    def test_breakaway_denied_is_one_failure_without_relaunch_or_grant_change(self):
        runtime = Path(self.target["extension"]["receiver_runtime_file"])
        runtime.parent.mkdir()
        runtime.write_text("original grant", encoding="utf-8")
        for manual in (False, True):
            with self.subTest(manual=manual), \
                 patch.object(hook, "os", SimpleNamespace(name="nt", environ=self.environment)), \
                 patch.object(hook, "load_installation_descriptor", return_value=self.descriptor), \
                 patch.object(hook, "reusable_owned_runtime", return_value=None), \
                 patch.object(hook.subprocess, "CREATE_NO_WINDOW", 0x08000000, create=True), \
                 patch.object(hook.subprocess, "CREATE_BREAKAWAY_FROM_JOB", 0x01000000, create=True), \
                 patch.object(hook.subprocess, "Popen", side_effect=PermissionError(5, "breakaway denied")) as launch:
                with self.assertRaisesRegex(PermissionError, "breakaway denied"):
                    hook.prepare_current() if manual else hook.prepare(self.event)
                launch.assert_called_once()
                self.assertEqual(runtime.read_text(encoding="utf-8"), "original grant")

    def test_manual_command_exposes_creation_failure_and_nonzero_exit(self):
        output = io.StringIO()
        with patch.object(sys, "argv", [str(Path(hook.__file__)), "--prepare-current"]), \
             patch.object(sys, "stdout", output), \
             patch.object(hook, "prepare_current", side_effect=PermissionError(5, "breakaway denied")) as prepare:
            self.assertEqual(hook.main(), 1)
        prepare.assert_called_once_with()
        self.assertIn("receiver_prepare_unavailable", json.loads(output.getvalue())["systemMessage"])
        self.assertIn("breakaway denied", output.getvalue())

    def test_session_start_without_session_id_does_not_become_manual_prepare(self):
        event = {key: value for key, value in self.event.items() if key != "session_id"}
        result, launch = self.prepare(event)
        self.assertIn("event_thread_missing", result)
        launch.assert_not_called()

    def test_stop_prevents_launch_and_log_creation(self):
        Path(self.target["stop_file"]).touch()
        result, launch = self.prepare()
        self.assertIn("original_STOP_present", result)
        launch.assert_not_called()
        self.assertFalse(Path(self.target["extension"]["receiver_runtime_file"]).parent.exists())

    def test_event_cannot_replace_native_thread(self):
        result, launch = self.prepare({**self.event, "session_id": "another-thread"})
        self.assertIn("event_thread_mismatch", result)
        launch.assert_not_called()

    def test_missing_environment_never_reads_registry(self):
        for field in ("CODEX_APP_TOOLS_PIPE_PATH",):
            with self.subTest(field=field):
                environment = self.environment.copy()
                self.environment.pop(field)
                with patch.object(hook, "registered_target") as lookup:
                    result, launch = self.prepare()
                self.assertIn("original_desktop_environment_missing", result)
                lookup.assert_not_called()
                launch.assert_not_called()
                self.environment = environment

    def test_receiver_keeps_owner_and_drops_other_host_markers(self):
        self.environment.update(DSH_SESSION_ID="upstream", OPENCODE_SESSION_ID="inherited")
        before = self.environment.copy()
        result, launch = self.prepare()
        self.assertIn("receiver_prepare_ready:", result)
        child = self.child_environment(launch)
        self.assertEqual(child["CODEX_THREAD_ID"], "own-thread")
        self.assertEqual(child["CODEX_APP_TOOLS_PIPE_PATH"], "own-fixture-pipe")
        self.assertNotIn("DSH_SESSION_ID", child)
        self.assertNotIn("OPENCODE_SESSION_ID", child)
        self.assertEqual(before, self.environment)

    def test_native_hook_owner_is_scoped_to_preparation_and_child(self):
        self.environment.pop("CODEX_THREAD_ID")
        original = self.environment.copy()
        events = [{**self.event, "source": source} for source in ("startup", "resume", "compact")]
        events.append({"hook_event_name": "UserPromptSubmit", "session_id": "own-thread", "prompt": "native prompt contents"})
        for event in events:
            with self.subTest(event=event):
                result, launch = self.prepare(event)
                self.assertIn("receiver_prepare_ready: 3002-s031", result)
                launch.assert_called_once()
                child = self.child_environment(launch)
                self.assertEqual(child, {**original, "CODEX_THREAD_ID": "own-thread", hook.TRANSPORT_ENV: str(self.transport)})
                self.assertNotIn("native prompt contents", str(child))
                self.assertEqual(self.environment, original)

    def test_native_hook_owner_uses_existing_receiver_connection_checks(self):
        self.environment.pop("CODEX_THREAD_ID")
        original = self.environment.copy()
        runtime = Path(self.target["extension"]["receiver_runtime_file"])
        runtime.parent.mkdir()
        runtime.write_bytes(b"original grant")
        for reusable in (456, None):
            with self.subTest(reusable=reusable), \
                 patch.object(hook, "reusable_owned_runtime", return_value=reusable) as check:
                result, launch = self.prepare()
            check.assert_called_once_with(runtime, Path(self.target["stop_file"]),
                                          environment={**original, "CODEX_THREAD_ID": "own-thread", hook.TRANSPORT_ENV: str(self.transport)})
            if reusable is None:
                self.assertIn("receiver_prepare_ready", result)
                launch.assert_called_once()
            else:
                self.assertIn("receiver_prepare_reused", result)
                launch.assert_not_called()
            self.assertEqual(runtime.read_bytes(), b"original grant")
            self.assertEqual(self.environment, original)

    def test_native_hook_owner_still_checks_stop_home_and_manual_environment(self):
        self.environment.pop("CODEX_THREAD_ID")
        stop = Path(self.target["stop_file"])
        stop.touch()
        result, launch = self.prepare()
        self.assertIn("original_STOP_present", result)
        launch.assert_not_called()
        stop.unlink()
        result, launch = self.prepare(manual=True)
        self.assertIn("original_desktop_environment_missing", result)
        launch.assert_not_called()
        self.register_rooter("own-thread")
        with self.assertRaisesRegex(ValueError, "contact_thread_ambiguous"):
            self.prepare()

    def test_transport_query_error_does_not_publish_pipe_in_hook_error(self):
        with patch.object(hook, 'publish_current', side_effect=FileNotFoundError(2, 'missing', 'private-pipe')):
            with self.assertRaises(hook.ReceiverError) as caught:
                self.prepare()
        self.assertEqual(caught.exception.code, 'desktop_transport_unavailable')
        self.assertNotIn('private-pipe', str(caught.exception))

    def test_explicitly_unsupported_transport_skips_preparation_without_reloading(self):
        for reason in ('profile', 'product', 'pipe'):
            code = f'desktop_transport_{reason}_unsupported'
            with self.subTest(reason=reason), \
                 patch.object(hook, 'publish_current', side_effect=hook.TransportProblem(code)), \
                 patch.object(hook, 'reusable_owned_runtime') as reuse, \
                 patch.object(hook, 'retire_owned_runtime') as retire:
                result, launch = self.prepare()
                self.assertEqual(result, f'receiver_prepare_skipped: {code}')
                reuse.assert_not_called()
                retire.assert_not_called()
                launch.assert_not_called()
        self.assertFalse(Path(self.target['extension']['receiver_runtime_file']).parent.exists())

    def test_startup_resume_compact_are_processed(self):
        for source in ("clear", "fork"):
            result, launch = self.prepare({**self.event, "source": source})
            self.assertIn("unsupported_event", result)
            launch.assert_not_called()
        for source in ("startup", "resume", "compact"):
            with self.subTest(source=source):
                result, launch = self.prepare({**self.event, "source": source})
                self.assertIn("receiver_prepare_ready", result)
                launch.assert_called_once()

    def test_compact_respects_owner_and_stop(self):
        event = {**self.event, "source": "compact"}
        result, launch = self.prepare({**event, "session_id": "another-thread"})
        self.assertIn("event_thread_mismatch", result)
        launch.assert_not_called()
        stop = Path(self.target["stop_file"])
        stop.write_text("Human STOP", encoding="utf-8")
        contact = self.source / "private-data/contact/native-targets.json"
        before = contact.read_bytes()
        result, launch = self.prepare(event)
        self.assertIn("original_STOP_present", result)
        launch.assert_not_called()
        self.assertEqual(contact.read_bytes(), before)
        self.assertEqual(stop.read_text(encoding="utf-8"), "Human STOP")

    def test_user_prompt_prepares_only_its_registered_owner(self):
        event = {"hook_event_name": "UserPromptSubmit", "session_id": "own-thread",
                 "prompt": "ordinary work; not a receiver message"}
        result, launch = self.prepare(event)
        self.assertIn("receiver_prepare_ready: 3002-s031", result)
        launch.assert_called_once()
        self.assertNotIn(event["prompt"], str(launch.call_args))
        self.assertEqual(self.child_environment(launch),
                         {**self.environment, hook.TRANSPORT_ENV: str(self.transport)})

    def test_user_prompt_cannot_supply_another_or_missing_session(self):
        for session in ("another-thread", None):
            event = {"hook_event_name": "UserPromptSubmit"}
            if session is not None:
                event["session_id"] = session
            result, launch = self.prepare(event)
            self.assertIn("event_thread_mismatch" if session else "event_thread_missing", result)
            launch.assert_not_called()

    def test_healthy_receiver_is_reused_without_child_or_file_changes(self):
        runtime = Path(self.target["extension"]["receiver_runtime_file"])
        runtime.parent.mkdir()
        runtime.write_text("existing private grant", encoding="utf-8")
        contact = self.source / "private-data/contact/native-targets.json"
        original = runtime.read_bytes(), contact.read_bytes()
        with patch.object(hook, "reusable_owned_runtime", return_value=456):
            for event in (self.event, {**self.event, "source": "compact"},
                          {"hook_event_name": "UserPromptSubmit", "session_id": "own-thread"}):
                result, launch = self.prepare(event)
                self.assertIn("receiver_prepare_reused: 3002-s031 PID 456", result)
                launch.assert_not_called()
        self.assertEqual((runtime.read_bytes(), contact.read_bytes()), original)
        self.assertEqual(list(runtime.parent.iterdir()), [runtime])

    def test_connection_unknown_preserves_grant_without_child_or_logs(self):
        runtime = Path(self.target["extension"]["receiver_runtime_file"])
        runtime.parent.mkdir()
        runtime.write_text("unverified original grant", encoding="utf-8")
        with patch.object(hook, "reusable_owned_runtime", side_effect=hook.ReceiverError(
                "receiver_connection_unknown", "keep registration", 503)):
            with self.assertRaises(hook.ReceiverError) as caught:
                self.prepare()
        self.assertEqual(caught.exception.code, "receiver_connection_unknown")
        self.assertEqual(runtime.read_text(encoding="utf-8"), "unverified original grant")
        self.assertEqual(list(runtime.parent.iterdir()), [runtime])

    def test_no_registration_is_explicit(self):
        with self.assertRaisesRegex(ValueError, "contact_thread_not_registered"):
            hook.registered_target("unregistered", self.descriptor)

    def test_ambiguity_cannot_select_an_employee(self):
        self.register("3003", "3003-s009")
        with self.assertRaisesRegex(ValueError, "contact_thread_ambiguous"):
            self.prepare()

    def test_matching_contact_requires_existing_registered_home(self):
        (self.root / "3002/Workstations/3002-s031").rmdir()
        with self.assertRaises(hook.HomeProblem) as caught:
            self.prepare()
        self.assertEqual(caught.exception.code, "home_missing")
        (self.root / "3002/Workstations/3002-s031").mkdir()
        project_file = self.registry / "3002.json"
        value = json.loads(project_file.read_text(encoding="utf-8"))
        value["homes"] = ["3002-s099"]
        value["coordinator_home_id"] = "3002-s099"
        project_file.write_text(json.dumps(value), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "contact_thread_not_registered"):
            self.prepare()

    def test_new_employee_contact_needs_no_hook_change(self):
        self.register("3003", "3003-s099", "new-own-thread")
        self.environment["CODEX_THREAD_ID"] = "new-own-thread"
        result, launch = self.prepare({**self.event, "session_id": "new-own-thread"})
        self.assertIn("receiver_prepare_ready: 3003-s099", result)
        launch.assert_called_once()

    def test_only_authoritative_registry_roots_are_read(self):
        unrelated = self.root / "unregistered/private-data/contact/native-targets.json"
        unrelated.parent.mkdir(parents=True)
        unrelated.write_text("invalid unrelated data", encoding="utf-8")
        with patch.object(hook, "load_native_targets", wraps=hook.load_native_targets) as read:
            result, _ = self.prepare()
        self.assertIn("receiver_prepare_ready", result)
        read.assert_called_once_with(self.source, installation_path=self.descriptor["path"])

    def test_legacy_empty_roots_fail_without_reading_current_directory_contact(self):
        from paos_registry import RegistryProblem
        for project_id in ("1005", "2002", "2003"):
            (self.registry / f"{project_id}.json").write_text(json.dumps({
                "id": project_id, "root_path": "", "sessions": []}), encoding="utf-8")
        previous = Path.cwd()
        try:
            os.chdir(self.root / "3002")  # Has the real fixture's matching Contact.
            with patch.object(hook, "load_native_targets", wraps=hook.load_native_targets) as read:
                with self.assertRaises(RegistryProblem) as caught:
                    self.prepare()
            self.assertEqual(caught.exception.code, "project_schema_invalid")
            read.assert_not_called()
        finally:
            os.chdir(previous)

    def test_incomplete_binding_is_actionable_without_a_false_prepare_success(self):
        contact = self.source / "private-data/contact/native-targets.json"
        del self.target["extension"]["windows_python"]
        contact.write_text(json.dumps({"3002-s031": self.target}), encoding="utf-8")
        before = contact.read_bytes()
        with self.assertRaisesRegex(ValueError, "receiver_binding_incomplete"):
            self.prepare()
        self.assertEqual(contact.read_bytes(), before)

    def test_stdin_command_reports_missing_environment(self):
        environment = {key: value for key, value in os.environ.items()
                       if key not in {"CODEX_THREAD_ID", "CODEX_APP_TOOLS_PIPE_PATH"}}
        environment['PAOS_INSTALLATION_FILE'] = self.descriptor['path']
        runtime = Path(self.target['extension']['receiver_runtime_file'])
        runtime.parent.mkdir()
        result = subprocess.run([sys.executable, "-B", str(Path(hook.__file__))],
            input=json.dumps(self.event).encode("utf-8"), env=environment, capture_output=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        reply = json.loads(result.stdout)
        self.assertIn("original_desktop_environment_missing", reply["systemMessage"])
        self.assertIn('orient 3002 3002-s031 --resume', reply['hookSpecificOutput']['additionalContext'])
        observed = json.loads(runtime.with_name(runtime.name + '.lifecycle.jsonl').read_text('utf-8'))
        self.assertEqual(observed['event'], 'owner_hook_entered')
        self.assertEqual(observed['hook'], 'SessionStart')
        self.assertEqual(observed['source'], 'resume')
        self.assertFalse(observed['owner_thread_matches'])
        self.assertFalse(observed['desktop_connection_present'])
        self.assertFalse(runtime.exists())

    def test_compact_hook_records_source_before_missing_environment_guard(self):
        event = {**self.event, "source": "compact"}
        runtime = Path(self.target["extension"]["receiver_runtime_file"])
        runtime.parent.mkdir()
        with patch.dict(os.environ, {"PAOS_INSTALLATION_FILE": self.descriptor["path"]}, clear=True), \
             patch.object(hook, "load_installation_descriptor", return_value=self.descriptor):
            home = hook.observe_hook_entry(event)
            result = hook.prepare(event)
        self.assertEqual(home["home_id"], "3002-s031")
        self.assertIn("original_desktop_environment_missing", result)
        observed = json.loads(runtime.with_name(runtime.name + ".lifecycle.jsonl").read_text("utf-8"))
        self.assertEqual(observed["source"], "compact")
        self.assertFalse(observed["owner_thread_matches"])
        self.assertFalse(observed["desktop_connection_present"])
        self.assertFalse(runtime.exists())

    def test_manual_command_needs_original_environment_and_rejects_target_override(self):
        environment = {key: value for key, value in os.environ.items()
                       if key not in {"CODEX_THREAD_ID", "CODEX_APP_TOOLS_PIPE_PATH"}}
        for action in ("--prepare-current", "--update-current"):
            with self.subTest(action=action):
                command = [sys.executable, "-B", str(Path(hook.__file__)), action]
                result = subprocess.run(command, stdin=subprocess.DEVNULL, env=environment,
                                        capture_output=True, timeout=10)
                self.assertIn("original_desktop_environment_missing", json.loads(result.stdout)["systemMessage"])
                result = subprocess.run(command + ["--session-id", "another-thread"],
                                        stdin=subprocess.DEVNULL, env=environment, capture_output=True, timeout=10)
                self.assertEqual(result.returncode, 2)
                self.assertIn(b"unrecognized arguments", result.stderr)


if __name__ == "__main__":
    unittest.main()
