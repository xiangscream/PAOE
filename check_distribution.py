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
    "test_desktop_runtime.DesktopRuntimeTests.test_duplicate_and_local_files_rejected",
    "test_setup_memory.DesktopWorkspaceSetup.test_setup_cli_removes_legacy_obsidian_and_board_commands",
    "test_desktop_server.DesktopTests.test_desktop_reads_registered_methods_and_rechecks_the_original",
    "test_system_release.SystemReleaseTests.test_old_host_cannot_return_in_a_later_source_bundle",
    "test_desktop_bundle.ArchiveTests.test_repeatable_and_never_replaces_different_bytes",
    "test_desktop_bundle.ArchiveTests.test_machine_files_never_belong_in_desktop",
    "test_desktop_bundle.ArchiveTests.test_addons_are_companions_not_part_of_the_engine",
    "test_desktop_bundle.ArchiveTests.test_browser_never_gets_a_port_that_passes_http_but_blocks_navigation",
)


def required_checks(root):
    """Import tests from the unpacked distribution only, never the checkout."""
    for key in ('CODEX_THREAD_ID', 'OPENCODE_SESSION_ID', 'DSH_SESSION_ID'):
        os.environ.pop(key, None)
    os.chdir(root)
    sys.path[:] = [str(root / "tests"), str(root / "Core/tests"), str(root), *sys.path[1:]]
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


def check_desktop(path: Path, python_zip: Path, version: str, system: Path) -> None:
    """Check each runtime file against the source and official Python archive before exercising the packaged Windows app."""
    from desktop_release import ROOT, CLIPPER, desktop_files, python_files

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
    with zipfile.ZipFile(system) as source:
        desktop, clipper = desktop_files(source, system.stem + '/', python_files(python_zip))
    for bundle, prefix, originals in ((path, ROOT, desktop), (extension, CLIPPER, clipper)):
        with zipfile.ZipFile(bundle) as archive:
            if sorted(archive.namelist()) != sorted(prefix + name for name in originals):
                raise ValueError('Shipment differs from the runtime list: ' + bundle.name)
            for name, data in originals.items():
                if archive.read(prefix + name) != data:
                    raise ValueError('Different runtime bytes: ' + name)
    test = Path(__file__).parent / 'tests/test_desktop_bundle.py'
    subprocess.run([sys.executable, '-B', '-X', 'utf8', str(test), str(path.resolve())], check=True)


def check(path, commit, python_zip, desktop):
    info = release.verify(path)
    if info["system_commit"] != commit or path.stem != "PAOE-System-" + info["version"]:
        raise ValueError("Wrong commit or filename")
    expected = info["sha256"] + "  " + path.name
    if path.with_suffix(".zip.sha256").read_text("ascii").strip() != expected:
        raise ValueError("Checksum file mismatch")
    check_desktop(desktop, python_zip, info['version'], path)
    with tempfile.TemporaryDirectory() as scratch:
        root = Path(scratch) / path.stem
        with zipfile.ZipFile(path) as archive:
            if archive.read(path.stem + "/FILES.json") != path.with_name("FILES.json").read_bytes():
                raise ValueError("Sidecar manifest mismatch")
            archive.extractall(scratch)
        python = [sys.executable, "-B", "-X", "utf8"]
        subprocess.run([*python, str(root / "check_distribution.py"), "--required"],
                       cwd=root, check=True)
        # Run interactions against shipped assets so missing files fail here.
        with zipfile.ZipFile(desktop) as archive:
            archive.extractall(scratch)
        board = Path(scratch) / "PAOE-Desktop/app/system-board"
        board_env = {**os.environ, "BOARD_ROOT": str(board)}
        subprocess.run(["node", "--check", str(board / "desktop/boot.js")], cwd=root, check=True)
        for suite in ("test_system.py", "test_highlight.py", "test_signals.py"):
            subprocess.run([*python, "Core/tests/system-board/" + suite, "-v"], cwd=root, env=board_env, check=True)
        # A real Hook-to-member update must survive the desktop bundle.
        subprocess.run([*python, "Core/tests/system-board/test_activity.py", "-v"], cwd=root, env=board_env, check=True)
        subprocess.run([*python, "tests/ui/live_activity.py", "--count", "4"], cwd=root, env=board_env, check=True)
        subprocess.run([*python, "Core/tests/system-board/interaction.py"], cwd=root, env=board_env, check=True)
        # Skip already-verified REQUIRED cases & system-board subdir in verify.py to eliminate 100+ duplicate runs.
        skip_file = Path(scratch) / "already_verified_tests.txt"
        skip_file.write_text("\n".join(REQUIRED) + "\n", encoding="utf-8")
        subprocess.run([*python, "Core/code/paoe/scripts/verify.py",
                        "--skip-tests-file", str(skip_file),
                        "--exclude-subdirs", "system-board"],
                       cwd=root, check=True)
    print("Verified distribution", info, flush=True)


if __name__ == "__main__":
    if sys.argv[1:] == ["--required"]:
        required_checks(Path(__file__).resolve().parent)
    else:
        parser = argparse.ArgumentParser(description=__doc__)
        parser.add_argument("archive", type=Path)
        parser.add_argument("--commit", required=True)
        parser.add_argument("--python-zip", type=Path)
        parser.add_argument('--desktop', type=Path, required=True)
        args = parser.parse_args()
        check(args.archive.resolve(), args.commit, args.python_zip, args.desktop)
