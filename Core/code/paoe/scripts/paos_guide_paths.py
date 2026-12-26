"""Locate the installed Guide sources across the approved directory move."""

_MOVED_GUIDES = {
    "guide-project-work-world.md": "project-work-world-full.md",
    "guide-work-method.md": "work-method.md",
    "input-cleanup.md": "input-cleanup.md",
    "mint-checkpoints.md": "mint-checkpoints-full.md",
    "ops-entry.md": "ops-entry.md",
}


def guide_path(root, name):
    moved = _MOVED_GUIDES.get(name.casefold())
    if moved:
        target = (root / "Reference" / moved).resolve()
        if target.is_relative_to(root.resolve()) and target.is_file():
            return target
    return root / name
