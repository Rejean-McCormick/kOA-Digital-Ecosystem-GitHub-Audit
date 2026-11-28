"""Explicit, one-shot refresh of local audit aggregates and Pages dispatch.

No scheduled publication. Never upload raw reports or modify audited repositories.
"""
from pathlib import Path
import os
import subprocess

from .local_scan import run_local_audit, write_local_reports
from .dashboard import publish_reports
from .dashboard_sync import AUDIT_REPO, publish_to_github
from .windows_process import hidden_console_kwargs

ACTIONS_URL = f"https://github.com/{AUDIT_REPO}/actions"


def _gh(*args: str) -> None:
    try:
        result = subprocess.run(["gh", *args], capture_output=True, text=True,
                                timeout=90, env={**os.environ, "GH_PROMPT_DISABLED": "1"},
                                **hidden_console_kwargs())
    except FileNotFoundError as exc:
        raise RuntimeError("GitHub CLI (gh) absent. Installer gh et exécuter gh auth login.") from exc
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError("GitHub CLI : délai dépassé. Vérifier Actions avant de relancer.") from exc
    if result.returncode:
        # Avoid logging credentials or API response details.
        raise RuntimeError("GitHub CLI a échoué. Vérifier l'authentification, les droits Actions et " + ACTIONS_URL)


def refresh_dashboard(project: Path, roots: list[Path], out: Path, *,
                      max_depth: int = 4, limit: int = 0, progress=print) -> None:
    project = project.resolve()
    out = out.expanduser().resolve()
    if limit != 0 or not 0 <= max_depth <= 10:
        raise ValueError("Actualisation publique : limite 0 et profondeur de 0 à 10 requises.")
    if not roots or not all(root.expanduser().is_dir() for root in roots):
        raise ValueError("Racine locale introuvable.")
    if not out.is_relative_to((project / "reports").resolve()) or out.is_relative_to(project / "docs"):
        raise ValueError("Les rapports bruts doivent rester sous reports/ du projet.")
    if (project / "reports").is_symlink() or any((out / name).is_symlink() for name in ("audit.json", "audit.csv", "SUMMARY.md")):
        raise ValueError("Dossier de rapports ou fichier de sortie lié : actualisation refusée.")
    progress("[1/5] Vérification de GitHub CLI et du workflow Pages.")
    _gh("workflow", "view", "dashboard-pages.yml", "--repo", AUDIT_REPO, "--ref", "main", "--yaml")
    progress("[2/5] Audit local (lecture seule).")
    report = run_local_audit(roots, inventory_path=project / "data/initial_inventory.json",
                             max_depth=max_depth, limit=0, progress=progress)
    report["historical_legacy"] = []
    if not report["repositories_scanned"]:
        raise RuntimeError("Aucun dépôt scanné : aucune publication.")
    write_local_reports(out, report)
    source = out / "audit.json"
    progress("[3/5] Génération des agrégats publics.")
    publish_reports([source], project / "docs")
    progress("[4/5] Synchronisation du seul dashboard.json.")
    result = publish_to_github(project, [source], aggregates_only=True, progress=progress)
    if result.get("status") not in ("published", "already_current"):
        raise RuntimeError("Synchronisation non confirmée : aucun déploiement demandé.")
    progress("[5/5] Demande de déploiement Pages (republish).")
    _gh("workflow", "run", "dashboard-pages.yml", "--repo", AUDIT_REPO, "--ref", "main",
        "-f", "mode=republish", "-f", "preview_only=false")
    progress("Déploiement demandé, pas confirmé. Vérifier les jobs et l'approbation éventuelle : " + ACTIONS_URL)
