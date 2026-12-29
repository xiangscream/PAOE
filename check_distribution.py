"""Exercise the exact System ZIP in a disposable directory, without live Homes."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import zipfile

import release


# Pin required behaviours by name. Discovery alone can silently lose a test
# when a file disappears. A skip cannot satisfy a release promise.
REQUIRED = (
    "test_dsh_wake_receiver.DshWakeReceiverTests.test_chinese_space_path_auth_stop_and_duplicate_request_id",
    "test_dsh_wake_receiver.DshWakeReceiverTests.test_unbound_session_and_port_reclamation_on_unload",
    "test_dsh_wake_receiver.DshWakeReceiverTests.test_non_loopback_host_rejected",
    "test_default_completion_cleanup.DefaultCompletionTests.test_five_claimed_letters_only_finish_the_named_source",
    "test_phase_stage.StageCliTests.test_stage_keeps_main_plan_artifact_and_parallel_export",
    "test_phase_stage.StageCliTests.test_interruption_before_todo_keeps_reservation_for_identical_retry",
    "test_mint.MintTests.test_waiting_review_and_sleep_share_one_submission_on_the_independent_task",
    "test_mint.MintTests.test_due_timer_obeys_the_contact_stop_before_transport",
    "test_task_links.LinkTests.test_focus_and_plan_cannot_overwrite_a_concurrent_next_action",
    "test_task_links.LinkTests.test_cross_project_lines_keep_three_distinct_projects_and_do_not_load_the_file",
    "test_task_links.LinkTests.test_cross_project_unavailable_peer_does_not_hide_a_local_assignment",
    "test_task_links.LinkTests.test_cross_project_present_keeps_anchors_and_rejects_ambiguous_roots",
    "test_mail_installation_scope.MailInstallationScopeTests.test_cross_project_silent_send_then_notify_only_the_selected_recipient",
    "test_history_archive.HistoryArchiveTests.test_partial_delivery_multi_recipient_retries_only_missing_side",
    "test_task_links.LinkTests.test_lines_and_single_update_use_the_host_path_without_rewriting_registration",
    "test_wake_delivery.WakeDeliveryTests.test_active_timer_submits_once_across_restart",
    "test_wake_delivery.WakeDeliveryTests.test_active_mail_submits_once_without_copying_body",
    "test_wake_delivery.WakeDeliveryTests.test_claimed_deferred_mail_is_not_replayed_on_sleep",
    "test_wake_delivery.WakeDeliveryTests.test_deferred_mail_rechecks_binding_and_uncertainty",
    "test_task_links.LinkTests.test_active_target_gets_stage_once_before_sleep",
    "test_task_links.LinkTests.test_addressed_mail_does_not_claim_for_recipient_or_borrow_sender_task",
    "test_watch_journal.WatchJournalTests.test_watcher_step_keeps_todo_edits_local_and_rechecks_new_subscriptions",
    "test_watch_journal.WatchJournalTests.test_idle_timer_and_claimed_sleep_turn_read_without_a_writer",
    "test_phase_context.ContextReadTests.test_links_and_bold_prose_keep_the_decision_and_structured_fields",
    "test_phase_context.ContextReadTests.test_project_section_is_exact_and_ambiguous_anchors_fail",
    "test_codex_context_hook.CodexContextHookTests.test_prompt_loads_named_local_mail_only",
    "test_task_links.LinkTests.test_task_update_moves_only_owned_wait_preserves_plan_and_entrance",
    "test_task_links.LinkTests.test_ambiguous_wait_and_external_path_fail_before_write",
    "test_task_links.LinkTests.test_local_claim_and_result_keep_handwritten_body_and_other_task_bytes",
    "test_task_links.LinkTests.test_member_only_refresh_reaches_unedited_waiter_and_deduplicates_after_restart",
    "test_task_links.LinkTests.test_stage_notifications_are_targeted_without_unlocking_waiters",
    "test_task_links.LinkTests.test_empty_index_and_renamed_heading_are_distinct",
    "test_wake_delivery.WakeDeliveryTests.test_bridge_cross_project_and_rooter_retry_only_definite_refusals",
    "test_wake_delivery.WakeDeliveryTests.test_generic_retry_uses_source_facts_and_skips_claimed_or_handled_mail",
    "test_wake_delivery.WakeDeliveryTests.test_bridge_changed_binding_stop_and_uncertain_do_not_retry",
    "test_wake_delivery.WakeDeliveryTests.test_bridge_prior_mint_claim_keeps_original_refusal_and_request_id",
    "test_wake_delivery.WakeDeliveryTests.test_bridge_busy_mint_bundle_does_not_authorize_a_separate_send",
    "test_wake_delivery.WakeDeliveryTests.test_bridge_retry_reserves_before_native_reentry",
    "test_task_links.LinkTests.test_lines_multiple_focus_waits_and_no_mail",
    "test_task_links.LinkTests.test_lines_index_scoped_rooter_and_removed_pointer",
    "test_task_links.LinkTests.test_transfer_one_job_and_read_only_fyi",
    "test_task_links.LinkTests.test_transfer_keeps_sole_source_on_failed_todo_write_or_other_dependency",
    "test_task_links.LinkTests.test_transfer_unfinished_team_keeps_proof_until_all_direct",
    "test_task_links.LinkTests.test_compact_scoped_to_one_mid",
    "test_template_sync.TemplateSyncTests.test_history_heading_supports_obsidian_text_and_slug",
    "test_sleep_mail.SleepMailTests.test_both_directions_without_todo_or_wake",
    "test_sleep_mail.SleepMailTests.test_same_sleep_can_resume_work_and_receive_without_extra_wake",
    "test_sleep_mail.SleepMailTests.test_cancellation_races_reservation",
    "test_sleep_mail.SleepMailTests.test_interrupted_after_write_reconciles_after_reactivation",
    "test_sleep_mail.SleepMailTests.test_reactivation_between_reservation_and_submission",
    "test_watch_file_busy.BusyOriginalTests.test_start",
    "test_watch_file_busy.BusyOriginalTests.test_increment",
    "test_watch_file_busy.BusyOriginalTests.test_metadata_failure_is_per_file_on_scan_and_event",
    "test_phase_context.ContextReadTests.test_terminal_current_anchor_does_not_load_history_automatically",
    "test_phase_context.ContextReadTests.test_terminal_anchor_does_not_obscure_one_waiting_task",
    "test_headless.HeadlessTests.test_registered_staff_first_mail_and_retry",
    "test_headless.HeadlessTests.test_first_station_in_registered_project_with_reserved_folder",
    "test_headless.HeadlessTests.test_init_does_not_switch_legacy_mail",
    "test_system_release.SystemReleaseTests.test_machine_scan_covers_core_and_neutral_projects",
    "test_system_release.SystemReleaseTests.test_fresh_install_has_no_fake_home_and_reinit_preserves_bytes",
    "test_system_release.SystemReleaseTests.test_existing_registry_homes_libraries_and_stop_survive_repointing",
    "test_task_journal.Journal.test_new_task_and_old_commands_share_same_file",
    "test_task_journal.Journal.test_interruption_after_shared_note_does_not_lose_or_repeat_letter",
    "test_task_journal.Journal.test_resume_sees_latest_two_and_can_jump_to_something_earlier",
    "test_memory.Recall.test_change_remove_rename_and_rebuild_are_local",
    "test_workspace.Workspace.test_separate_install_and_original_note_survive_reopening",
    "test_receiver_ready.Startup.test_parent_checks_ready_exactly_once_and_does_not_kill_a_late_child",
    "test_obsidian_setup.InstallTests.test_dynamic_runtime_update_private_preservation_and_rollback",
    "test_desktop_bundle.ArchiveTests.test_repeatable_and_never_replaces_different_bytes",
    "test_desktop_bundle.ArchiveTests.test_machine_files_never_belong_in_desktop",
    "test_desktop_bundle.ArchiveTests.test_addons_are_companions_not_part_of_the_engine",
    "test_desktop_bundle.ArchiveTests.test_browser_never_gets_a_port_that_passes_http_but_blocks_navigation",
)


def required_checks(root):
    """Import tests from the unpacked distribution only, never the checkout."""
    os.chdir(root)
    sys.path[:] = [str(root / "tests"), str(root / "Core/tests"), *sys.path[1:]]
    suite = unittest.defaultTestLoader.loadTestsFromNames(REQUIRED)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    if (not result.wasSuccessful() or result.skipped or result.expectedFailures
            or result.testsRun != len(REQUIRED)):
        raise SystemExit("Required distribution checks missing, skipped or failed")


def check_home_entry(home: Path, command: str, env: dict[str, str]) -> None:
    """Follow the generated ENTRY from its Home and verify its actual answer."""
    system = Path(env['SystemRoot']) / 'System32'
    ps = system / 'WindowsPowerShell/v1.0/powershell.exe'
    # Without PATHEXT, PowerShell can dispatch .cmd asynchronously and return
    # before the child answers. Preserve only standard executable extensions.
    env = dict(env, PATH=str(system), PATHEXT='.COM;.EXE;.BAT;.CMD', SystemDrive=ps.drive)
    # Windows console helpers can outlive PowerShell and keep inherited pipe
    # handles open. Wait for the launcher itself; read its result from an
    # isolated stream. A successful shell with no answer does not pass.
    script = command + " --json project show 3003; exit $LASTEXITCODE"
    with tempfile.TemporaryFile() as output:
        subprocess.run([ps, '-NoProfile', '-NonInteractive', '-Command', script],
                       env=env, cwd=home, check=True, stdin=subprocess.DEVNULL, stdout=output, timeout=30)
        output.seek(0)
        reply = json.load(output)
    if not reply['ok'] or reply['project']['id'] != '3003':
        raise ValueError('ENTRY did not return the installed project')


def check_reconnect(plugins, env):
    """Move only the disposable plugin tree. Execute the original Home command unchanged."""
    import re
    import shutil

    vault = plugins.parent.parent
    root = vault.parent
    install = root / '个人 设置/installation.json'
    project = root / '临时 项目'
    project.mkdir()
    node = shutil.which('node')
    if not node:
        raise RuntimeError('Node required on the build host for the two host adapters')
    system = Path(env['SystemRoot']) / 'System32'
    # The Windows launcher uses chcp. Keep OS utilities, not the build host's Python.
    env = dict(env, PATH=str(system), SystemDrive=system.drive)

    def cli(*args):
        result = subprocess.run(
            [core / 'python/python.exe', '-B', '-X', 'utf8', core / 'Core/code/paoe/scripts/paos.py',
             '--installation-file', install, '--json', *args],
            env=env, cwd=root, capture_output=True, encoding='utf8', timeout=60)
        if result.returncode:
            raise RuntimeError(result.stderr or result.stdout)
        return json.loads(result.stdout)

    core = plugins / 'paoe-core'
    # The desktop grants its special import only to main.js, not to its children.
    entry_test = Path(__file__).resolve().parent / 'Core/tests/plugin_core.cjs'
    subprocess.run([node, entry_test, plugins], env=dict(
        env, PAOS_INSTALLATION_FILE=str(root / '桌面入口/installation.json')
    ), cwd=root, timeout=45, check=True)
    launcher = cli('install', 'connect', vault)['cli']
    cli('project', 'register', '3003', '--root', project, '--coordinator', 'S842')
    cli('workstation', 'init', '3003', 'S842', '--prepare-project')
    cli('project', 'home-add', '3003', 'S843')
    cli('workstation', 'init', '3003', 'S843', '--prepare-project', '--role', '校对原文')
    for staff in ('S842', 'S843'):
        cli('orient', '3003', staff, '--read')
        if cli('context', 'read', staff, '--reason', 'resume')['missing']:
            raise ValueError('New workstation cannot read its project')
    if list(project.rglob('*.py')):
        raise ValueError('The project should not contain copies of the program')
    home = project / 'Workstations/S842'
    entry = (home / 'ENTRY.md').read_text('utf8')
    command = re.search(r'```powershell\n([^\n]+)', entry)
    if not command or launcher not in command[1]:
        raise ValueError('ENTRY must use the installation launcher')
    moved = vault / '.alternate settings/plugins'
    moved.parent.mkdir()
    plugins.rename(moved)
    core = moved / 'paoe-core'
    cli('install', 'connect', vault)
    check_home_entry(home, command[1], env)
    adapter = core / 'Core/code/paoe/adapters/dsh/paos-core.mjs'
    subprocess.run([node, '--input-type=module', '-e', """
        import {pathToFileURL} from 'node:url'
        const [file, installation] = process.argv.slice(1)
        const {PaosCore} = await import(pathToFileURL(file))
        await new PaosCore({installation}).cli(['project', 'show', '3003'])
        // A bad explicit choice must fail, not silently switch interpreters.
        const explicit = new PaosCore({installation, python: 'missing-explicit-python.exe'})
        await explicit.cli(['install', 'show']).then(
          () => { throw Error('ignored explicit Python') },
          error => { if (error.code !== 'ENOENT') throw error })
    """, adapter, install], env=env, cwd=root, check=True, timeout=30)


def check_plugins(path: Path, version: str):
    """Exercise only shipped files, with no Python or Git on the child PATH."""
    from obsidian_release import PLUGINS

    with tempfile.TemporaryDirectory(prefix='PAOE 安装 ') as folder:
        root = Path(folder).resolve()
        plugins = root / '新库/.obsidian/plugins'
        with zipfile.ZipFile(path) as archive:
            for name in archive.namelist():
                release.validate_path(name)
            archive.extractall(plugins)
        if {p.name for p in plugins.iterdir()} != set(PLUGINS):
            raise ValueError('Expected exactly five plugin directories')
        for plugin in PLUGINS:
            directory = plugins / plugin
            manifest = json.loads((directory / 'manifest.json').read_bytes())
            if manifest['id'] != plugin or not (directory / 'main.js').stat().st_size:
                raise ValueError('Wrong plugin entry: ' + plugin)
        core = plugins / 'paoe-core'
        if (core / 'VERSION').read_text().strip() != version:
            raise ValueError('Wrong bundled version')
        source = core / 'Core/code/paoe'
        # The host loads the exported adapter files, not the source test tree.
        adapter = source / 'adapters/dsh-wake'
        package = json.loads((adapter / 'package.json').read_bytes())
        for pattern in package['files']:
            if not any(p.is_file() for p in adapter.glob(pattern)):
                raise ValueError('Missing DSH receiver file: ' + pattern)
        descriptor = root / 'installation.json'
        workspace = root / '工作区'
        env = {key: os.environ[key] for key in ('SystemRoot', 'WINDIR') if key in os.environ}
        env.update(PATH='', USERPROFILE=folder, HOME=folder, TEMP=folder, TMP=folder)

        def cli(*args):
            run = subprocess.run(
                [core / 'python/python.exe', '-B', '-X', 'utf8', source / 'scripts/paos.py',
                 '--installation-file', descriptor, '--json', *args],
                cwd=root, env=env, capture_output=True, encoding='utf-8', timeout=60)
            if run.returncode:
                raise RuntimeError(run.stderr or run.stdout)
            result = json.loads(run.stdout)
            if not result['ok']:
                raise ValueError(result)
            return result

        if cli('install', 'workspace', workspace)['action'] != 'created':
            raise ValueError('Fresh installation did not create a workspace')
        config = json.loads(descriptor.read_bytes())
        if Path(config['source_root']).resolve() != source or Path(config['system_root']).resolve() != workspace / 'System':
            raise ValueError('Installation did not select the bundled Core and fresh workspace')
        note = workspace / 'System/HOME.md'
        note.write_text('保留已有笔记', encoding='utf8')
        if cli('install', 'workspace', workspace)['action'] != 'reused' or note.read_text('utf8') != '保留已有笔记':
            raise ValueError('Existing workspace was not preserved')
        cli('install', 'show')
        cli('install', 'detect')
        with zipfile.ZipFile(path) as archive:
            if {p.relative_to(plugins).as_posix() for p in plugins.rglob('*') if p.is_file()} != set(archive.namelist()):
                raise ValueError('Installation changed the plugin file set')
            for name in archive.namelist():
                if (plugins / name).read_bytes() != archive.read(name):
                    raise ValueError('Installation modified ' + name)
        check_reconnect(plugins, env)
        print('Five plugins verified, embedded CLI created and reopened workspace', version)


def check_desktop(path: Path, plugins: Path, version: str, system: Path) -> None:
    """Compare editions byte for byte before exercising the packaged Windows app."""
    from desktop_release import ROOT, CLIPPER, source_folders

    if path.name != f'PAOE-Desktop-{version}-windows-x64.zip':
        raise ValueError('Wrong desktop bundle version')
    if path.stat().st_size >= 25_000_000:
        raise ValueError('Desktop ZIP exceeds the 25 MB budget')
    expected = hashlib.sha256(path.read_bytes()).hexdigest() + '  ' + path.name
    if path.with_suffix('.zip.sha256').read_text('ascii').strip() != expected:
        raise ValueError('Desktop checksum mismatch')
    extension = path.with_name(f'PAOE-Clipper-{version}.zip')
    digest = hashlib.sha256(extension.read_bytes()).hexdigest() + '  ' + extension.name
    if extension.with_suffix('.zip.sha256').read_text('ascii').strip() != digest:
        raise ValueError('Clipper checksum mismatch')
    with zipfile.ZipFile(system) as source, zipfile.ZipFile(plugins) as companion:
        desktop, clipper = source_folders(source, system.stem + '/')
        desktop.update({'app/' + name: companion.read(name) for name in companion.namelist()})
    for bundle, prefix, originals in ((path, ROOT, desktop), (extension, CLIPPER, clipper)):
        with zipfile.ZipFile(bundle) as archive:
            if sorted(archive.namelist()) != sorted(prefix + name for name in originals):
                raise ValueError('Shipment differs from the runtime list: ' + bundle.name)
            for name, data in originals.items():
                if archive.read(prefix + name) != data:
                    raise ValueError('Different runtime bytes: ' + name)
    test = Path(__file__).parent / 'tests/test_desktop_bundle.py'
    subprocess.run([sys.executable, '-B', '-X', 'utf8', str(test), str(path.resolve())], check=True)


def check(path, commit, plugins=None, desktop=None):
    info = release.verify(path)
    if info["system_commit"] != commit or path.stem != "PAOE-System-" + info["version"]:
        raise ValueError("Wrong commit or filename")
    expected = info["sha256"] + "  " + path.name
    if path.with_suffix(".zip.sha256").read_text("ascii").strip() != expected:
        raise ValueError("Checksum file mismatch")
    if desktop and not plugins:
        raise ValueError('--desktop requires the companion --plugins archive')
    if plugins:
        if plugins.name != f"PAOE-Obsidian-{info['version']}-windows-x64.zip":
            raise ValueError("Wrong plugin bundle version")
        checksum = hashlib.sha256(plugins.read_bytes()).hexdigest() + "  " + plugins.name
        if plugins.with_suffix(".zip.sha256").read_text("ascii").strip() != checksum:
            raise ValueError("Plugin checksum mismatch")
        check_plugins(plugins, info["version"])
        if desktop:
            check_desktop(desktop, plugins, info['version'], path)
    with tempfile.TemporaryDirectory() as scratch:
        root = Path(scratch) / path.stem
        with zipfile.ZipFile(path) as archive:
            if archive.read(path.stem + "/FILES.json") != path.with_name("FILES.json").read_bytes():
                raise ValueError("Sidecar manifest mismatch")
            archive.extractall(scratch)
        python = [sys.executable, "-B", "-X", "utf8"]
        subprocess.run([*python, str(root / "check_distribution.py"), "--required"],
                       cwd=root, check=True)
        # Exercise the exact plugin installed in a fresh vault. Accessing a
        # file next to build.py would hide a missing file in the runtime list.
        bundle = subprocess.check_output(
            [*python, "Core/obsidian/system-board/build.py", scratch],
            cwd=root, text=True, encoding="utf-8").strip()
        fresh = Path(scratch) / "vault/.obsidian/plugins"
        with zipfile.ZipFile(bundle) as archive:
            archive.extractall(fresh)
        plugin = fresh / "system-board"
        plugin_env = {**os.environ, "BOARD_PLUGIN": str(plugin)}
        # Exercise the unpacked files, including the catalog that the
        # browser-only interaction fixture substitutes with sample data.
        print("System board: packaged reader, local open and offline interactions", flush=True)
        subprocess.run(["node", "--check", str(plugin / "main.js")], cwd=root, check=True)
        subprocess.run(["node", "Core/tests/system-board/methods.cjs"], cwd=root, env=plugin_env, check=True)
        for suite in ("test_system.py", "test_highlight.py", "test_signals.py"):
            subprocess.run([*python, "Core/tests/system-board/" + suite, "-v"], cwd=root, check=True)
        # A real Hook-to-member update must survive the standalone plugin bundle.
        subprocess.run([*python, "Core/tests/system-board/test_activity.py", "-v"], cwd=root, env=plugin_env, check=True)
        subprocess.run([*python, "tests/ui/live_activity.py", "--count", "4"], cwd=root, env=plugin_env, check=True)
        subprocess.run(["node", "Core/tests/system-board/open.cjs"], cwd=root, check=True)
        subprocess.run([*python, "Core/tests/system-board/interaction.py"], cwd=root, env=plugin_env, check=True)
        subprocess.run([*python, "Core/code/paoe/scripts/verify.py"],
                       cwd=root, check=True)
    print("Verified distribution", info, flush=True)


if __name__ == "__main__":
    if sys.argv[1:] == ["--required"]:
        required_checks(Path(__file__).resolve().parent)
    else:
        parser = argparse.ArgumentParser(description=__doc__)
        parser.add_argument("archive", type=Path)
        parser.add_argument("--commit", required=True)
        parser.add_argument("--plugins", type=Path)
        parser.add_argument('--desktop', type=Path)
        args = parser.parse_args()
        check(args.archive.resolve(), args.commit, args.plugins, args.desktop)
