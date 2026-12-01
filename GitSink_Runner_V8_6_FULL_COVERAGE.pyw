# -*- coding: utf-8 -*-
"""GitSink Runner V8.6 — Sync All, Fetch All et Force GitSink All.

Python >= 3.9 (Windows), Tkinter. Le JSON est lu seulement.
Mode manuel, SYNC ALL intelligent, FETCH ALL sans batch, FORCE GITSINK ALL.
Les batches restent soumis aux controles d'autorisation et de securite.
Tous les checkouts sous la racine sont observes. Les depots publics hors C0
sont admissibles seulement apres verification live et confirmation globale.
Aucun clone, pull, force-push ou changement des inventaires par le Runner.
"""

import csv
import json
import os
import queue
import re
import subprocess
import threading
import traceback
import tkinter as tk
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path, PureWindowsPath
from tkinter import filedialog, messagebox, ttk
from urllib.parse import urlsplit
from urllib.request import Request, urlopen
from urllib.error import URLError

APP_VERSION = '8.6.0-koa-full-coverage'
TARGET_FILE = 'GitSink.bat'
DEFAULT_COMMIT_MESSAGE = 'Automated-update'
DEFAULT_ROOT = Path(r'C:\mycode')
DEFAULT_WORKERS = 2
LOG_REFRESH_MS = 70

OWNER = 'rejean-mccormick'
# Les registres C0 restent distincts. Les autres checkouts sont verifies
# contre le catalogue public GitHub et soumis a confirmation explicite.
APPROVED_SCOPE = 'PUBLIC'
VERIFIABLE_STATUSES = frozenset({
    'local_git_marker_seen',
    'github_and_local_remote_verified',
    # Statut d'inventaire admissible; origin local recontrole avant execution.
    'github_verified_local_origin_unverified',
    'github_public_verified_live',
})
HISTORICAL_FOLDERS = frozenset({'01-text_based_git', '02-experimental'})
PRUNE_DIRS = {
    '.git', '.venv', 'venv', '__pycache__', 'node_modules', '.next',
    '.cache', '.pytest_cache', '.mypy_cache', 'dist', 'build', 'target',
    '.tox', '.git-backups', '.terraform', '.pnpm-store',
}
FIELDS = [
    'github_repo', 'scope', 'inventory_status', 'inventory_source', 'local_path', 'path_category',
    'fetch_allowed', 'catalog_state',
    'check_status', 'execution_allowed', 'reason', 'git_marker_kind',
    'origin_url', 'origin_matches', 'origin_check', 'origin_canonical', 'branch', 'commit',
    'has_gitsink', 'gitsink_checked', 'gitsink_path', 'run_result',
    'last_run_result', 'last_run_at', 'fetch_result', 'fetch_at',
    'sync_status', 'sync_details', 'sync_dirty', 'sync_change_count',
    'sync_upstream', 'sync_ahead', 'sync_behind', 'sync_checked_at',
    'sync_file_examples', 'sync_change_types', 'ui_diagnostic', 'ui_reason',
    'selected_for_execution',
    'suggested_path', 'suggestion_source',
]



# Les resultats passes sont informatifs SEULEMENT. Ils ne modifient ni
# l'inventaire source de verite, ni les controles d'autorisation de push.
HISTORY_FILENAME = 'GitSink_KOA_execution_history.json'
RECORDED_RESULT_PREFIXES = (
    'SUCCES_CODE_', 'ECHEC_CODE_', 'BLOQUE_', 'TIMEOUT_', 'ERREUR_',
)


def execution_report_directory():
    downloads = Path.home() / 'Downloads'
    return downloads if downloads.is_dir() else Path(__file__).resolve().parent


def run_history_key(repo, local_path):
    return str(repo).casefold() + '\n' + normalize_path(local_path)


def recorded_run_result(value):
    return isinstance(value, str) and value.startswith(RECORDED_RESULT_PREFIXES)


def result_display(value):
    if value == 'EN_ATTENTE':
        return 'EN ATTENTE'
    if value == 'EN_COURS':
        return 'EN COURS'
    if value == 'FETCH_OK':
        return 'FETCH OK (aucun batch)'
    if value == 'SAUTE_PROPRE':
        return 'IGNORE (propre apres fetch)'
    if not recorded_run_result(value):
        return '— (aucune execution connue)'
    if value.startswith('SUCCES_CODE_'):
        return 'SUCCES (' + value.rsplit('_', 1)[-1] + ')'
    if value.startswith('ECHEC_CODE_'):
        return 'ECHEC (' + value.rsplit('_', 1)[-1] + ')'
    return 'ECHEC (' + value + ')'


def result_tag(record):
    status = record['check_status']
    if status != 'PRET':
        return ('error' if status in ('DOSSIER_ABSENT', 'GIT_ABSENT',
                'ORIGIN_DIFFERENT', 'GIT_INVALIDE', 'CHEMIN_AMBIGU',
                'REMOTE_INATTENDU') else 'warning')
    if record.get('fetch_result') not in ('', None, 'FETCH_OK'):
        return 'error'
    last = record.get('last_run_result', '')
    if recorded_run_result(last) and not last.startswith('SUCCES_CODE_'):
        return 'error'
    if last in ('EN_ATTENTE', 'EN_COURS'):
        return 'warning'
    if sync_result_tag(record) != 'ok':
        return sync_result_tag(record)
    return 'historical' if record['path_category'] == 'RANGEMENT_HISTORIQUE' else 'ok'


def load_execution_history(directory):
    """Reprend les derniers vrais resultats Runner (V8.2 compris).

    Les simulations NON_LANCE ne masquent jamais un resultat de batch.
    Une saisie manuelle/externe ne peut pas etre detectee.
    """
    history = {}

    def absorb(repo, path, result, when):
        if not repo or not path or not recorded_run_result(result):
            return
        when = str(when or '')
        key = run_history_key(repo, path)
        previous = history.get(key)
        if not previous or when >= previous['at']:
            history[key] = {'repo': repo, 'local_path': path,
                            'result': result, 'at': when}

    # Derniers rapports: le dernier rapport peut ne concerner qu'un depot.
    # On ne doit donc pas ecraser les resultats des 48 autres par NON_LANCE.
    for report in sorted(directory.glob('GitSink_KOA_inventory_*.json')):
        try:
            payload = json.loads(report.read_text(encoding='utf-8-sig'))
            when = payload.get('generated_at', '')
            rows = payload.get('repositories', [])
            if not isinstance(rows, list):
                continue
            for row in rows:
                if isinstance(row, dict):
                    if 'fetch_result' in row:
                        absorb(row.get('github_repo'), row.get('local_path'),
                               row.get('last_run_result'), row.get('last_run_at'))
                    else:
                        absorb(row.get('github_repo'), row.get('local_path'),
                               row.get('run_result'), when)
        except (OSError, ValueError, TypeError, AttributeError):
            continue

    # Etat additionnel ecrit apres CHAQUE batch termine, meme si le Runner
    # est ferme avant que le dernier rapport global soit produit.
    try:
        payload = json.loads((directory / HISTORY_FILENAME).read_text(encoding='utf-8-sig'))
        for item in payload.get('results', []):
            if isinstance(item, dict):
                absorb(item.get('repo'), item.get('local_path'),
                       item.get('result'), item.get('at'))
    except (OSError, ValueError, TypeError, AttributeError):
        pass
    return history


def save_execution_history(directory, history):
    """Ecriture atomique; aucune mutation de repositories.json."""
    destination = directory / HISTORY_FILENAME
    temporary = directory / (HISTORY_FILENAME + '.tmp')
    payload = {'version': 1, 'generated_at': datetime.now().isoformat(timespec='seconds'),
               'results': sorted(history.values(), key=lambda e: (e['repo'], e['local_path']))}
    temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + '\n',
                         encoding='utf-8')
    os.replace(temporary, destination)


def json_candidates(scan_root, app_directory=None):
    """Emplacements probables, y compris le checkout confirme par l'utilisateur."""
    base = Path(scan_root)
    here = Path(app_directory) if app_directory else Path(__file__).resolve().parent
    candidates = [
        base / 'kOA_Digital_Ecosystem' / 'kOA_Digital_Ecosystem' / 'docs' / 'inventory' / 'repositories.json',
        base / 'kOA' / 'kOA_Digital_Ecosystem' / 'docs' / 'inventory' / 'repositories.json',
        base / 'kOA_Digital_Ecosystem' / 'docs' / 'inventory' / 'repositories.json',
        base / 'kOA' / 'kOA-Digital-Ecosystem' / 'docs' / 'inventory' / 'repositories.json',
        here / 'docs' / 'inventory' / 'repositories.json',
        here / 'repositories.json',
    ]
    seen = set()
    for candidate in candidates:
        key = normalize_path(candidate)
        if key not in seen:
            seen.add(key)
            yield candidate


def find_json(scan_root):
    for candidate in json_candidates(scan_root):
        if candidate.is_file():
            return candidate
    return next(json_candidates(scan_root))


def validate_inventory_source(path, scan_root):
    """N'accepte que docs/inventory/repositories.json du checkout kOA local."""
    p = Path(path)
    if (p.name.casefold() != 'repositories.json'
            or p.parent.name.casefold() != 'inventory'
            or p.parent.parent.name.casefold() != 'docs'):
        raise ValueError('Source refusee : choisir kOA_Digital_Ecosystem/docs/inventory/repositories.json')
    if not is_within(p, scan_root):
        raise ValueError('Le JSON doit etre dans la racine locale selectionnee.')
    if not any(x.casefold().replace('-', '_') == 'koa_digital_ecosystem'
               for x in p.parts):
        raise ValueError('Le JSON doit appartenir au checkout kOA_Digital_Ecosystem.')
    if not p.is_file():
        raise ValueError('Inventaire kOA introuvable.')
    return p


def path_category(local):
    """Indice de rangement, jamais une preuve que le projet est obsolete."""
    parts = {p.casefold() for p in PureWindowsPath(local or '').parts}
    if HISTORICAL_FOLDERS.intersection(parts):
        return 'RANGEMENT_HISTORIQUE'
    return 'COURANT_OU_INCONNU'


def identity_key(record):
    return (record['github_repo'].casefold(), normalize_path(record['local_path']))


def normalize_path(path):
    """Compare des chemins sans tenir compte de la casse sous Windows."""
    return os.path.normpath(os.path.realpath(os.fspath(path))).replace('\\', '/').casefold()


def is_within(path, root):
    p = normalize_path(path)
    r = normalize_path(root).rstrip('/')
    return p == r or p.startswith(r + '/')


def parse_github_identity(url):
    """Retourne owner/repo, ou '' si le remote n'est pas un repo GitHub valide."""
    if not url or not isinstance(url, str):
        return ''
    raw = url.strip()
    if raw.startswith('git@github.com:'):
        slug = raw.split(':', 1)[1]
    elif raw.startswith('ssh://git@github.com/'):
        slug = raw.split('ssh://git@github.com/', 1)[1]
    elif raw.startswith('git://github.com/'):
        slug = raw.split('git://github.com/', 1)[1]
    elif raw.startswith(('https://', 'http://')):
        parts = urlsplit(raw)
        if (parts.hostname or '').lower() != 'github.com':
            return ''
        slug = parts.path.lstrip('/')
    else:
        return ''
    slug = slug.strip('/').split('?', 1)[0].split('#', 1)[0]
    if slug.lower().endswith('.git'):
        slug = slug[:-4]
    tokens = slug.split('/')
    if len(tokens) != 2 or not all(tokens):
        return ''
    if not all(re.fullmatch(r'[A-Za-z0-9_.-]+', t) for t in tokens):
        return ''
    return '/'.join(tokens)


def normalize_remote(url):
    """Ne jamais journaliser une URL brute contenant des identifiants."""
    identity = parse_github_identity(url)
    if identity:
        return 'https://github.com/' + identity
    if not url:
        return ''
    # On evite d'imprimer toute URL non-GitHub, car elle pourrait contenir un token.
    return '(remote non-GitHub ou non reconnu)'


def remote_direct_state(repo_dir, expected_identity):
    """Identite DIRECTE exigee : config origin brute, effective et push.

    N'accepte jamais les anciennes URL, une reecriture insteadOf ni un push
    vers un depot different. Aucune requete et aucune redirection GitHub.
    """
    raw = git_read(repo_dir, 'config', '--local', '--get-all', 'remote.origin.url')
    effective = git_read(repo_dir, 'remote', 'get-url', '--all', 'origin')
    push_raw = git_read(repo_dir, 'config', '--local', '--get-all', 'remote.origin.pushurl')
    push_effective = git_read(repo_dir, 'remote', 'get-url', '--push', '--all', 'origin')
    old_id = parse_github_identity(raw)
    expected = expected_identity.casefold()
    if not raw or not effective or not push_effective:
        return False, 'ORIGIN_MANQUANT', old_id
    if '\n' in raw or '\n' in push_raw or '\n' in effective or '\n' in push_effective:
        return False, 'URL_MULTIPLE', old_id
    # raw + effective sont controles afin de ne pas accepter insteadOf.
    for url in (raw, effective, push_effective):
        if parse_github_identity(url).casefold() != expected:
            return False, 'REMOTE_NON_CANONIQUE', old_id
    if push_raw and parse_github_identity(push_raw).casefold() != expected:
        return False, 'PUSHURL_NON_CANONIQUE', old_id
    return True, 'EXACT_DIRECT', old_id


def json_execution_candidate(record):
    return (record.get('catalog_state') == 'PUBLIC_ACTIF'
            and record['scope'] == APPROVED_SCOPE
            and record['inventory_status'] in VERIFIABLE_STATUSES
            and record['github_repo'].casefold().startswith(OWNER + '/'))


def git_read(repo_dir, *args):
    try:
        result = subprocess.run(
            ['git', *args], cwd=os.fspath(repo_dir),
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, errors='replace', timeout=20,
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
        )
        return result.stdout.strip() if result.returncode == 0 else ''
    except (OSError, subprocess.TimeoutExpired):
        return ''


# Le scan ne fait NI fetch ni ls-remote : les compteurs ahead/behind sont
# compares aux refs de suivi deja presentes localement, pas au GitHub vivant.
# Les fichiers ignores par .gitignore sont exclus par Git comme d'habitude.
def inspect_git_sync(repo_dir):
    """Diagnostic Git lecture seule : worktree/index et suivi distant local."""
    state = {
        'sync_status': 'INCONNU', 'sync_details': '',
        'sync_dirty': False, 'sync_change_count': 0,
        'sync_upstream': '', 'sync_ahead': None, 'sync_behind': None,
        'sync_checked_at': datetime.now().isoformat(timespec='seconds'),
        'sync_file_examples': [], 'sync_change_types': {},
    }
    env = os.environ.copy()
    # Evite l'ecriture optionnelle de l'index et les verrous durant l'audit.
    env['GIT_OPTIONAL_LOCKS'] = '0'

    def query(*args):
        try:
            return subprocess.run(
                ['git', *args], cwd=os.fspath(repo_dir),
                stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                text=True, errors='replace', timeout=25, env=env,
                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
            )
        except (OSError, subprocess.TimeoutExpired):
            return None

    worktree = query('status', '--porcelain=v1', '--untracked-files=normal',
                     '--ignore-submodules=none')
    if worktree is None or worktree.returncode != 0:
        state['sync_status'] = 'ERREUR GIT'
        state['sync_details'] = 'Impossible de lire git status (aucune conclusion de synchro).'
        return state
    changes = worktree.stdout.splitlines()
    state['sync_dirty'] = bool(changes)
    state['sync_change_count'] = len(changes)
    # Des exemples concrets permettent de savoir POURQUOI une ligne est ambree.
    # Aucune lecture du contenu des fichiers, et aucune operation d'ecriture.
    state['sync_file_examples'] = changes[:30]
    kinds = Counter()
    for entry in changes:
        flag = entry[:2]
        if flag == '??':
            kinds['nouveaux'] += 1
        elif 'D' in flag:
            kinds['supprimes'] += 1
        elif 'R' in flag:
            kinds['renommes'] += 1
        elif 'A' in flag:
            kinds['ajoutes'] += 1
        elif 'M' in flag or 'T' in flag:
            kinds['modifies'] += 1
        else:
            kinds['autres'] += 1
    state['sync_change_types'] = dict(kinds)

    upstream = query('rev-parse', '--abbrev-ref', '--symbolic-full-name', '@{upstream}')
    if upstream is None or upstream.returncode != 0 or not upstream.stdout.strip():
        state['sync_status'] = 'MODIFS / AMONT ABSENT' if changes else 'AMONT ABSENT'
        state['sync_details'] = (
            f'{len(changes)} changement(s) index/worktree. ' if changes else 'Arbre de travail propre. '
        ) + 'Aucune branche amont suivie. Comparaison GitHub impossible sans configuration.'
        return state
    state['sync_upstream'] = upstream.stdout.strip()

    divergence = query('rev-list', '--left-right', '--count', 'HEAD...@{upstream}')
    if divergence is None or divergence.returncode != 0:
        state['sync_status'] = 'MODIFS / ECART INCONNU' if changes else 'ECART INCONNU'
        state['sync_details'] = ('Suivi amont present mais comparaison des commits impossible. '
                                 'Aucune requete reseau effectuee.')
        return state
    try:
        ahead, behind = (int(x) for x in divergence.stdout.split())
    except (ValueError, TypeError):
        state['sync_status'] = 'ECART INCONNU'
        state['sync_details'] = 'Format de divergence Git non reconnu.'
        return state
    state['sync_ahead'] = ahead
    state['sync_behind'] = behind
    if ahead and behind:
        label = 'DIVERGENCE'
    elif behind:
        label = 'COMMITS A RECUPERER'
    elif ahead:
        label = 'COMMITS A POUSSER'
    else:
        label = 'PROPRE (CACHE)'
    if changes:
        label = ('MODIFS LOCALES' if label == 'PROPRE (CACHE)'
                 else 'MODIFS + DIVERGENCE' if ahead and behind
                 else 'MODIFS + RETARD' if behind
                 else 'MODIFS + COMMITS')
    state['sync_status'] = label
    state['sync_details'] = (
        f'{len(changes)} changement(s) index/worktree, {ahead} commit(s) en avance, '
        f'{behind} commit(s) en retard par rapport a {state["sync_upstream"]}. '
        'Comparaison des refs locales : cette inspection ne lance aucun fetch.'
    )
    return state


def sync_can_push(record):
    """Choix UI conservateur : uniquement changements locaux sans retard connu."""
    return (record.get('execution_allowed') is True
            and record.get('sync_behind') == 0
            and record.get('sync_ahead') is not None
            and (record.get('sync_dirty') or record.get('sync_ahead', 0) > 0))


def sync_result_tag(record):
    label = record.get('sync_status', 'NON VERIFIE')
    if 'DIVERGENCE' in label or 'ERREUR' in label:
        return 'error'
    if label != 'PROPRE (CACHE)':
        return 'warning'
    return 'ok'


def describe_visible_status(record):
    """Diagnostic court pour le tableau, indépendant de la couleur."""
    prep = record.get('check_status', '')
    if prep != 'PRET':
        return 'BLOQUE', (record.get('reason') or prep or 'Controle prealable incomplet')

    sync = record.get('sync_status', 'NON VERIFIE')
    changed = int(record.get('sync_change_count') or 0)
    ahead = record.get('sync_ahead')
    behind = record.get('sync_behind')
    last = record.get('last_run_result', '')
    is_failure = recorded_run_result(last) and not last.startswith('SUCCES_CODE_')

    if 'DIVERGENCE' in sync or (ahead and behind):
        signal, explanation = 'DIVERGENCE', (
            f'{ahead or 0} commit(s) a pousser, {behind or 0} a recuperer'
            + (f', {changed} changement(s) locaux' if changed else '')
            + ' ; resoudre avant tout push')
    elif behind:
        signal, explanation = 'EN RETARD', (
            f'{behind} commit(s) distants a recuperer (cache)'
            + (f' et {changed} changement(s) locaux' if changed else '')
            + ' ; examiner avant tout push')
    elif sync in ('ERREUR GIT', 'ECART INCONNU', 'MODIFS / ECART INCONNU'):
        signal, explanation = 'A VERIFIER', (
            f'{changed} changement(s) locaux ; ' if changed else '') + (
            record.get('sync_details') or 'Comparaison Git impossible')
    elif 'AMONT ABSENT' in sync:
        signal, explanation = 'AMONT ABSENT', (
            f'{changed} changement(s) locaux ; ' if changed else '') + (
            'aucune branche de suivi configuree ; impossible de comparer les commits')
    elif changed or (ahead is not None and ahead > 0):
        fragments = []
        if changed:
            kinds = record.get('sync_change_types') or {}
            breakdown = ', '.join(f'{n} {name}' for name, n in kinds.items() if n)
            fragments.append(f'{changed} changement(s) locaux' + (f' ({breakdown})' if breakdown else ''))
        if ahead:
            fragments.append(f'{ahead} commit(s) a pousser')
        signal, explanation = 'A SYNCHRONISER', '; '.join(fragments) + ' ; examiner, puis GitSink si voulu'
    elif sync == 'PROPRE (CACHE)':
        signal, explanation = 'LOCAL PROPRE', '0 changement local ; comparaison des refs locales'
        if record.get('fetch_result') == 'FETCH_OK':
            explanation += ' ; origin actualise par fetch'
        else:
            explanation += ' ; aucun fetch reussi dans cette operation'
    else:
        signal, explanation = 'A VERIFIER', record.get('sync_details') or sync

    if record.get('fetch_result') not in ('', None, 'FETCH_OK'):
        signal = 'ECHEC DU FETCH'
        explanation = record['fetch_result'] + ' ; ' + explanation
    elif is_failure:
        signal = 'ECHEC DU BATCH'
        explanation = f'{result_display(last)} au dernier lancement ; {explanation}'
    elif last in ('EN_ATTENTE', 'EN_COURS'):
        signal = result_display(last).upper()
        explanation = 'Batch en attente/en cours ; ' + explanation
    elif record.get('path_category') == 'RANGEMENT_HISTORIQUE':
        signal = 'DOSSIER HISTORIQUE' if signal == 'LOCAL PROPRE' else signal
        explanation += ' ; emplacement historique protege'
    return signal, explanation


def sync_dashboard_text(records):
    rows = list(records)
    n = len(rows)
    ready = sum(r.get('check_status') == 'PRET' for r in rows)
    clean = sum(r.get('sync_status') == 'PROPRE (CACHE)' for r in rows)
    changed = sum(bool(r.get('sync_dirty')) for r in rows)
    pending = sum(bool(sync_can_push(r)) for r in rows)
    problematic = sum(r.get('sync_status') not in ('PROPRE (CACHE)', 'NON VERIFIE')
                      and not sync_can_push(r) for r in rows)
    failed = sum(recorded_run_result(r.get('last_run_result', '')) and
                 not r.get('last_run_result', '').startswith('SUCCES_CODE_') for r in rows)
    fetchable = sum(bool(r.get('fetch_allowed')) for r in rows)
    return (f'{ready}/{n} PRET PUSH | {fetchable} PRET FETCH | {clean} locaux propres (cache) | '
            f'{changed} avec modifications   |   {pending} a pousser   |   '
            f'{problematic} a examiner   |   {failed} dernier(s) batch(s) en echec')


def marker_kind(path):
    marker = Path(path) / '.git'
    try:
        if marker.is_dir():
            return 'directory'
        if marker.is_file():
            return 'file'
    except OSError:
        pass
    return ''


def batch_is_failfast(batch_path):
    """Controle prudent: heuristique, pas une garantie formelle de securite."""
    try:
        contents = Path(batch_path).read_text(encoding='utf-8-sig', errors='replace')
    except OSError:
        return False
    commands = '\n'.join(
        line.strip() for line in contents.splitlines()
        if line.strip() and not re.match(r'(?i)^\s*(?:REM\b|::)', line)
    )
    # L'ancien batch ne verifiait pas errorlevel et se terminait par pause.
    if re.search(r'(?im)^\s*(?:pause\b|set\s+/p\b)', commands):
        return False
    if re.search(r'(?im)\bgit\s+(?:-c\s+\S+\s+)?push\b[^\r\n]*(?:--force(?:-with-lease|-if-includes)?\b|--mirror\b|--all\b|\s-f(?:\s|$)|\s\+refs/)', commands):
        return False
    if len(re.findall(r'(?i)\bif\s+errorlevel\s+\d+', commands)) < 3:
        return False
    if not all(re.search(r'(?i)\bgit\s+(?:-c\s+\S+\s+)?' + op + r'\b', commands)
               for op in ['add', 'commit', 'push']):
        return False
    return True


def load_koa_inventory(path):
    with Path(path).open('r', encoding='utf-8-sig') as f:
        payload = json.load(f)
    if isinstance(payload, list):
        rows = payload
    elif isinstance(payload, dict) and isinstance(payload.get('repositories'), list):
        rows = payload['repositories']
    else:
        raise ValueError('Format non reconnu: liste JSON ou objet {"repositories": [...]} attendu.')
    if not rows:
        raise ValueError('Inventaire JSON vide: traitement refuse.')
    if not all(isinstance(x, dict) for x in rows):
        raise ValueError('Chaque entree du JSON doit etre un objet.')
    if not any('github_repo' in x and 'local_root' in x for x in rows):
        raise ValueError('Le fichier ne semble pas etre docs/inventory/repositories.json de kOA.')
    return rows


COMPANION_STATUSES = frozenset({
    'github_repository_verified_local_git_marker_reported_origin_unverified',
    'github_repository_verified_local_working_root_reported_origin_unverified',
})


def public_catalog(log):
    """Catalogue live public, sans token ni secrets; pagination complete ou echec."""
    result = {}
    try:
        for page in range(1, 101):
            url = f'https://api.github.com/users/{OWNER}/repos?type=owner&per_page=100&page={page}'
            req = Request(url, headers={'Accept': 'application/vnd.github+json',
                                      'User-Agent': 'GitSink-Runner-8.6'})
            with urlopen(req, timeout=15) as response:
                rows = json.load(response)
            if not isinstance(rows, list):
                raise ValueError('Catalogue GitHub non valide')
            for item in rows:
                full = item.get('full_name', '')
                if (isinstance(full, str) and full.casefold().startswith(OWNER + '/')
                        and item.get('private') is False):
                    result[full.casefold()] = item
            if len(rows) < 100:
                log(f'Catalogue GitHub public : {len(result)} depot(s)')
                return result
        raise ValueError('Limite de pagination atteinte')
    except (OSError, URLError, ValueError, TypeError, AttributeError) as exc:
        log(f'CATALOGUE INDISPONIBLE : {type(exc).__name__}; fetch et push bloques; audit local disponible.')
        return None


def load_full_inventory(path, scan_root, catalog, log, *, include_extra=True):
    """Fusion en memoire uniquement, avec provenance et sans masquer les doublons."""
    entries = [dict(row, inventory_source='C0') for row in load_koa_inventory(path)]
    for filename, source, expected in (
        ('companion-tools.v1.json', 'COMPANION', 'koa.ecosystem.companion-tools.v1'),
        ('additional-repositories.v1.json', 'ADDITIONAL', 'koa.additional-repository-inventory.v1'),
    ):
        sibling = Path(path).with_name(filename)
        if not sibling.is_file():
            log(f'REGISTRE ABSENT : {sibling}; scan local maintenu.')
            continue
        if not is_within(sibling, scan_root):
            raise ValueError(f'Registre hors racine : {filename}')
        payload = json.loads(sibling.read_text(encoding='utf-8-sig'))
        if not isinstance(payload, dict) or payload.get('format') != expected:
            raise ValueError(f'Format invalide : {filename}')
        rows = load_koa_inventory(sibling)
        for raw in rows:
            row = dict(raw, inventory_source=source)
            if source == 'COMPANION':
                # Le registre compagnon n'a ni scope ni status GitSink.
                row['scope'] = 'PUBLIC' if raw.get('identity_status') in COMPANION_STATUSES else ''
                row['status'] = ('github_verified_local_origin_unverified' if row['scope'] else '')
            entries.append(row)
            wiki = raw.get('wiki')
            if isinstance(wiki, dict) and wiki.get('local_root'):
                parent = str(raw.get('github_repo') or '')
                entries.append({'github_repo': parent + '.wiki', 'local_root': wiki['local_root'],
                                'inventory_source': 'WIKI_DECLARE', 'scope': row.get('scope', ''),
                                'status': row.get('status', '')})
    known_paths = {normalize_path(e['local_root']) for e in entries if e.get('local_root')}
    known_ids = {str(e.get('github_repo') or '').casefold() for e in entries}
    markers = scan_git_markers(scan_root)
    log(f'Checkouts .git locaux detectes : {len(markers)}')
    for path_local in markers:
        if normalize_path(path_local) in known_paths:
            continue
        ident = parse_github_identity(git_read(path_local, 'config', '--local', '--get', 'remote.origin.url'))
        key = ident.casefold()
        if not ident or not key.startswith(OWNER + '/'):
            entries.append({'github_repo': ident, 'local_root': os.fspath(path_local),
                            'inventory_source': 'LOCAL_AUTRE', 'scope': 'DISCOVERY',
                            'status': 'decouvert_hors_json'})
            continue
        entries.append({'github_repo': ident, 'local_root': os.fspath(path_local),
                        'inventory_source': 'WIKI_LOCAL' if key.endswith('.wiki') else 'LOCAL_OWNER',
                        'scope': 'PUBLIC', 'status': 'github_public_verified_live'})
        known_ids.add(key)
    if catalog is not None:
        for key, item in sorted(catalog.items()):
            if key not in known_ids:
                entries.append({'github_repo': item['full_name'], 'local_root': '',
                                'inventory_source': 'GITHUB_SEUL', 'scope': 'PUBLIC',
                                'status': 'github_public_verified_live'})
    for row in entries:
        key = str(row.get('github_repo') or '').casefold()
        source = row['inventory_source']
        parent = key[:-5] if key.endswith('.wiki') else key
        meta = catalog.get(parent) if catalog is not None else None
        row['catalog_state'] = ('INDISPONIBLE' if catalog is None else
                                'NON_PUBLIC_OU_ABSENT' if meta is None else
                                'ARCHIVE' if meta.get('archived') is True else
                                'DESACTIVE' if meta.get('disabled') is True else 'PUBLIC_ACTIF')
        # Aucun envoi ni fetch en cas de catalogue indisponible; le diagnostic local reste visible.
        if row['catalog_state'] != 'PUBLIC_ACTIF' or (source != 'C0' and not include_extra):
            row['scope'] = 'DISCOVERY'
        if row['catalog_state'] in ('ARCHIVE', 'DESACTIVE', 'NON_PUBLIC_OU_ABSENT'):
            row['scope'] = 'DISCOVERY'
    log('Sources : ' + ' | '.join(f'{k}={v}' for k, v in sorted(Counter(e['inventory_source'] for e in entries).items())))
    return entries, len(markers)


def empty_record(entry):
    gh = str(entry.get('github_repo') or '').strip()
    local = str(entry.get('local_root') or '').strip()
    return {
        'github_repo': gh,
        'scope': str(entry.get('scope') or '').strip(),
        'inventory_status': str(entry.get('status') or '').strip(),
        'inventory_source': entry.get('inventory_source', 'C0'),
        'catalog_state': entry.get('catalog_state', ''), 'fetch_allowed': False,
        'local_path': local, 'path_category': path_category(local),
        'check_status': '', 'execution_allowed': False, 'reason': '',
        'git_marker_kind': '', 'origin_url': '', 'origin_matches': False,
        'origin_check': '', 'origin_canonical': '',
        'branch': '', 'commit': '', 'has_gitsink': False,
        'gitsink_checked': False, 'gitsink_path': '', 'run_result': 'NON_LANCE',
        'last_run_result': 'NON_LANCE', 'last_run_at': '',
        'fetch_result': '', 'fetch_at': '',
        'sync_status': 'NON VERIFIE', 'sync_details': '',
        'sync_dirty': False, 'sync_change_count': 0,
        'sync_upstream': '', 'sync_ahead': None, 'sync_behind': None,
        'sync_checked_at': '', 'sync_file_examples': [], 'sync_change_types': {},
        'suggested_path': '', 'suggestion_source': '',
        'selected_for_execution': False,
    }


def inspect_entry(entry, scan_root):
    """Controle de coherence entre le JSON et le repo; ne modifie rien."""
    r = empty_record(entry)
    gh = r['github_repo']
    local = r['local_path']
    if r['catalog_state'] in ('ARCHIVE', 'DESACTIVE'):
        r['check_status'] = r['catalog_state']
        r['reason'] = 'Depot GitHub archive ou desactive : observation seulement'
        return r
    if not gh:
        r['check_status'] = 'IDENTITE_INCONNUE'
        r['reason'] = 'github_repo absent du JSON'
        return r
    if not local:
        r['check_status'] = 'NON_LOCALISE'
        r['reason'] = 'Aucun chemin local_root fourni par le JSON'
        return r
    if not os.path.isabs(local):
        r['check_status'] = 'CHEMIN_NON_ABSOLU'
        r['reason'] = 'local_root doit etre un chemin absolu'
        return r
    if not is_within(local, scan_root):
        r['check_status'] = 'HORS_RACINE'
        r['reason'] = 'Chemin en dehors de la racine scannee'
        return r
    path = Path(local)
    if not path.is_dir():
        r['check_status'] = 'DOSSIER_ABSENT'
        r['reason'] = 'Chemin local inexistant'
        return r
    kind = marker_kind(path)
    r['git_marker_kind'] = kind
    if not kind:
        r['check_status'] = 'GIT_ABSENT'
        r['reason'] = 'Ni fichier ni dossier .git au chemin attendu'
        return r

    top = git_read(path, 'rev-parse', '--show-toplevel')
    if not top or normalize_path(top) != normalize_path(path):
        r['check_status'] = 'GIT_INVALIDE'
        r['reason'] = 'git rev-parse ne confirme pas ce repertoire comme racine Git'
        return r
    raw_origin = git_read(path, 'config', '--local', '--get', 'remote.origin.url')
    actual_gh = parse_github_identity(raw_origin)
    r['origin_url'] = normalize_remote(raw_origin)
    direct, check, _ = remote_direct_state(path, gh)
    r['origin_matches'] = direct
    r['origin_check'] = check
    r['origin_canonical'] = gh if direct else ''
    r['branch'] = git_read(path, 'branch', '--show-current')
    r['commit'] = git_read(path, 'rev-parse', '--short=12', 'HEAD')
    r.update(inspect_git_sync(path))
    bat = path / TARGET_FILE
    r['has_gitsink'] = bat.is_file()
    r['gitsink_path'] = os.fspath(bat) if r['has_gitsink'] else ''
    r['gitsink_checked'] = batch_is_failfast(bat) if r['has_gitsink'] else False

    eligible_json = json_execution_candidate(r)
    if not eligible_json:
        r['check_status'] = 'HORS_AUTORISATION'
        r['reason'] = ('Entree non approuvee pour execution: '
                       f"scope={r['scope'] or '(ancien JSON)'}, "
                       f"status={r['inventory_status'] or '(absent)'}, catalogue={r['catalog_state']}")
    elif not actual_gh:
        r['check_status'] = 'ORIGIN_INCONNU'
        r['reason'] = 'Pas de remote GitHub origin identifiable'
    elif not r['origin_matches']:
        r['check_status'] = 'ORIGIN_DIFFERENT'
        r['reason'] = f'Remote non directe vers {gh} ({r["origin_check"]}, trouve : {actual_gh})'
    else:
        r['fetch_allowed'] = True
    if eligible_json and r['origin_matches'] and not r['has_gitsink']:
        r['check_status'] = 'BATCH_ABSENT'
        r['reason'] = 'GitSink.bat absent de ce depot'
    elif eligible_json and r['origin_matches'] and not r['gitsink_checked']:
        r['check_status'] = 'BATCH_NON_SECURISÉ'
        r['reason'] = ('GitSink.bat ancien/interactif ou sans controles errorlevel; '
                       'remplacer localement le batch par la version fail-fast')
    elif eligible_json and r['origin_matches']:
        r['check_status'] = 'PRET'
        r['reason'] = ('Controles techniques OK; push soumis a selection manuelle ' 
                       'apres simulation OU clic SYNC ALL')
        r['execution_allowed'] = True
    return r


def enforce_unique_identities(rows):
    """Un meme owner/repo deux fois dans le JSON reste ambigu, meme sous deux chemins."""
    ids = {}
    for record in rows:
        if record['github_repo']:
            ids.setdefault(record['github_repo'].casefold(), []).append(record)
    for group in ids.values():
        if len(group) > 1:
            for record in group:
                record['check_status'] = 'IDENTITE_AMBIGUE'
                record['reason'] = 'Identite presente a plusieurs chemins/entrees; corriger le registre ou retirer le doublon'
                record['suggested_path'] = ' | '.join(x['local_path'] for x in group if x['local_path'] and x is not record)
                record['suggestion_source'] = 'IDENTITE_AMBIGUE'
                record['execution_allowed'] = False
                record['fetch_allowed'] = False
    return rows


def enforce_unique_paths(rows):
    by_path = {}
    for record in rows:
        p = record['local_path']
        if p:
            by_path.setdefault(normalize_path(p), []).append(record)
    for group in by_path.values():
        # Deux identites pour un chemin identique : ne rien lancer dans ce dossier.
        github_ids = {x['github_repo'].casefold() for x in group}
        if len(group) > 1:
            for r in group:
                r['check_status'] = 'CHEMIN_AMBIGU'
                r['reason'] = 'Chemin declare plusieurs fois dans le JSON (identites: ' + ', '.join(sorted(github_ids)) + ')' 
                r['execution_allowed'] = False
                r['fetch_allowed'] = False
    return rows


def _skip_scan_directory(path):
    """Ne suit pas les liens symboliques et jonctions Windows (Repo Locations)."""
    try:
        return (path.is_symlink()
                or (hasattr(os.path, 'isjunction') and os.path.isjunction(path))
                or (hasattr(path, 'is_junction') and path.is_junction()))
    except OSError:
        return True


def scan_git_markers(scan_root):
    """Inventorie les racines avec .git dossier/fichier, sans toucher aux depots."""
    discovered = []
    for dirname, dirs, files in os.walk(scan_root, topdown=True, followlinks=False):
        here = Path(dirname)
        if '.git' in dirs or '.git' in files:
            discovered.append(here)
        dirs[:] = [d for d in dirs if d not in PRUNE_DIRS
                   and not _skip_scan_directory(here / d)]
    return sorted(discovered, key=lambda p: os.fspath(p).casefold())


def normalize_repo_name(value):
    """Indice par nom de dossier, PAS une verification d'identite."""
    return ''.join(ch for ch in value.casefold() if ch.isalnum())


def discover_other_repos(scan_root, inventory_rows, log=lambda *_: None):
    """Rapproche les .git locaux du JSON; n'ajoute AUCUNE autorisation de push.

    Les suggestions sont exclusivement consultatives : aucun local_root n'est
    modifie et le JSON de kOA demeure la source de verite.
    """
    locations = scan_git_markers(scan_root)
    known_paths = {normalize_path(x['local_path']) for x in inventory_rows
                   if x['local_path']}
    identities, names = {}, {}
    extra = []
    for location in locations:
        raw = git_read(location, 'config', '--local', '--get', 'remote.origin.url')
        # Pas d'identite si origin est absent ou contient plusieurs lignes.
        identity = parse_github_identity(raw) if '\n' not in raw else ''
        if identity:
            identities.setdefault(identity.casefold(), []).append(location)
        names.setdefault(normalize_repo_name(location.name), []).append(location)
        if normalize_path(location) in known_paths:
            continue
        r = empty_record({'github_repo': identity, 'local_root': os.fspath(location),
                          'status': 'decouvert_hors_json', 'scope': 'DISCOVERY'})
        r['git_marker_kind'] = marker_kind(location)
        r['origin_url'] = normalize_remote(raw)
        r['has_gitsink'] = (location / TARGET_FILE).is_file()
        r['gitsink_path'] = os.fspath(location / TARGET_FILE) if r['has_gitsink'] else ''
        r['check_status'] = 'HORS_JSON'
        r['reason'] = ('Dossier avec .git non declare a cet emplacement dans '
                       'l\'inventaire kOA. Aucune execution autorisee.')
        extra.append(r)
        log(f'HORS JSON {location} — lecture seule')

    suggestions = 0
    for record in inventory_rows:
        # Pas besoin de suggestion quand le chemin attendu contient deja .git.
        local = record['local_path']
        if local and any(normalize_path(p) == normalize_path(local) for p in locations):
            continue
        key = record['github_repo'].casefold()
        origin_options = [p for p in identities.get(key, [])
                          if not local or normalize_path(p) != normalize_path(local)]
        # On ne propose par nom que lorsqu'aucune correspondance origin n'existe.
        if origin_options:
            candidates, source = origin_options, 'ORIGIN_DECLARE'
        else:
            shortname = record['github_repo'].rsplit('/', 1)[-1]
            candidates = [p for p in names.get(normalize_repo_name(shortname), [])
                          if not local or normalize_path(p) != normalize_path(local)]
            source = 'NOM_DOSSIER_NON_VERIFIE'
        if len(candidates) == 1:
            record['suggested_path'] = os.fspath(candidates[0])
            record['suggestion_source'] = source
            suggestions += 1
            log(f"SUGGESTION {record['github_repo']}: {candidates[0]} "
                f"({source}; JSON inchange; push interdit a ce chemin)")
        elif len(candidates) > 1:
            record['suggested_path'] = ' | '.join(os.fspath(p) for p in candidates)
            record['suggestion_source'] = source + '_AMBIGU'
            suggestions += 1
            log(f"AMBIGU {record['github_repo']}: {len(candidates)} dossiers candidats")
    return extra, len(locations), suggestions


def export_reports(scan_root, json_path, records, log=lambda *_: None):
    stamp = datetime.now().strftime('%Y%m%d_%H%M%S')
    downloads = execution_report_directory()
    csv_path = downloads / f'GitSink_KOA_inventory_{stamp}.csv'
    json_report_path = downloads / f'GitSink_KOA_inventory_{stamp}.json'
    for rec in records:
        rec['ui_diagnostic'], rec['ui_reason'] = describe_visible_status(rec)
    with csv_path.open('w', newline='', encoding='utf-8-sig') as stream:
        writer = csv.DictWriter(stream, fieldnames=FIELDS, extrasaction='ignore')
        writer.writeheader()
        writer.writerows(records)
    payload = {
        'generated_at': datetime.now().isoformat(timespec='seconds'),
        'runner_version': APP_VERSION,
        'source_inventory_json': os.fspath(json_path),
        'source_inventory_files': [os.fspath(Path(json_path).with_name(name)) for name in
                                   ('repositories.json', 'companion-tools.v1.json', 'additional-repositories.v1.json')],
        'ready_to_fetch': sum(bool(x.get('fetch_allowed')) for x in records),
        'scan_root': os.fspath(scan_root),
        'row_count': len(records),
        'ready_to_run': sum(x['execution_allowed'] for x in records),
        'status_counts': dict(Counter(x['check_status'] for x in records)),
        'repositories': records,
    }
    json_report_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    log(f'RAPPORT CSV  : {csv_path}')
    log(f'RAPPORT JSON : {json_report_path}')
    return csv_path, json_report_path


def run_gitsink(record, comment, log, scan_root, *, non_interactive=False):
    path = Path(record['local_path'])
    # Recontrole au moment du push: ni ancien scan ni autre source d'identites.
    if (not record['selected_for_execution']
            or not record['execution_allowed']
            or not json_execution_candidate(record)
            or not is_within(path, scan_root)):
        log(f"BLOQUE {record['github_repo']}: selection, JSON ou racine non conforme")
        return 'BLOQUE_AUTORISATION'
    direct, reason, _ = remote_direct_state(path, record['github_repo'])
    if not direct or not marker_kind(path) or not batch_is_failfast(path / TARGET_FILE):
        log(f"BLOQUE {record['github_repo']}: controle Git avant execution ({reason})")
        return 'BLOQUE_RECONTROLE'
    if normalize_path(git_read(path, 'rev-parse', '--show-toplevel')) != normalize_path(path):
        log(f"BLOQUE {record['github_repo']}: racine Git modifiee")
        return 'BLOQUE_RACINE_GIT'
    comspec = os.environ.get('COMSPEC', r'C:\Windows\System32\cmd.exe')
    env = os.environ.copy()
    if non_interactive:
        env['GIT_TERMINAL_PROMPT'] = '0'
        env['GCM_INTERACTIVE'] = 'never'
        # Le GitSink standard utilise git push sans refspec : garder 'simple'.
        env['GIT_CONFIG_COUNT'] = '1'
        env['GIT_CONFIG_KEY_0'] = 'push.default'
        env['GIT_CONFIG_VALUE_0'] = 'simple'
    try:
        result = subprocess.run(
            [comspec, '/d', '/c', TARGET_FILE, comment],
            cwd=os.fspath(path), env=env, stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, errors='replace', timeout=300,
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
        )
        for ln in result.stdout.splitlines():
            log(f'OUT {path.name}: {ln}')
        for ln in result.stderr.splitlines():
            log(f'ERR {path.name}: {ln}')
        # Seuls les scripts fail-fast sont executes, mais le code retour reste
        # un signal, pas une preuve cryptographique que toutes les etapes ont reussi.
        if result.returncode == 0:
            log(f'OK {path}: batch retourne 0')
            return 'SUCCES_CODE_0'
        log(f'ECHEC {path}: code retour {result.returncode}')
        return f'ECHEC_CODE_{result.returncode}'
    except subprocess.TimeoutExpired:
        log(f'ECHEC {path}: timeout apres 300 secondes')
        return 'TIMEOUT_300S'
    except Exception as exc:
        log(f'ECHEC {path}: {exc}')
        return f'ERREUR_{type(exc).__name__}'




def sync_all_needs_work(record):
    """La selection auto porte sur les vrais changements, pas les depots propres.

    Un compte de retard en cache ne suffit pas pour exclure un candidat :
    le fetch obligatoire determinera la verite distante avant tout push.
    """
    ahead = record.get('sync_ahead')
    return (record.get('execution_allowed') is True
            and (record.get('sync_dirty') is True
                 or (isinstance(ahead, int) and ahead > 0)))


def fetch_origin(record, log, scan_root):
    """Fetch seul: refs distantes, jamais de batch, commit, pull ou push."""
    path = Path(record['local_path'])
    name = record['github_repo']
    def finish(result):
        record['fetch_result'] = result
        record['fetch_at'] = datetime.now().isoformat(timespec='seconds')
        return result

    if (not record.get('fetch_allowed') or not json_execution_candidate(record)
            or not is_within(path, scan_root)):
        log(f'FETCH BLOQUE {name}: autorisation ou chemin non conforme')
        return finish('BLOQUE_AUTORISATION')
    direct, _, _ = remote_direct_state(path, name)
    if (not direct or not marker_kind(path)
            or normalize_path(git_read(path, 'rev-parse', '--show-toplevel')) != normalize_path(path)):
        log(f'FETCH BLOQUE {name}: origin ou racine Git non conforme')
        return finish('BLOQUE_RECONTROLE')
    env = os.environ.copy()
    env['GIT_TERMINAL_PROMPT'] = '0'
    env['GCM_INTERACTIVE'] = 'never'
    log(f'FETCH {name}: actualisation des refs distantes')
    try:
        fetched = subprocess.run(
            ['git', '-c', 'credential.interactive=never', 'fetch', '--no-tags',
             '--no-recurse-submodules', '--prune', '--no-prune-tags', '--refmap=',
             'origin', '+refs/heads/*:refs/remotes/origin/*'],
            cwd=os.fspath(path), env=env, stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, errors='replace', timeout=120,
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        log(f'FETCH BLOQUE {name}: {type(exc).__name__}')
        return finish('ERREUR_FETCH')
    if fetched.returncode != 0:
        log(f'FETCH BLOQUE {name}: code {fetched.returncode}')
        return finish('ERREUR_FETCH')
    direct, _, _ = remote_direct_state(path, name)
    if not direct:
        log(f'FETCH BLOQUE {name}: origin modifie pendant le fetch')
        return finish('BLOQUE_RECONTROLE')
    log(f'FETCH OK {name}')
    return finish('FETCH_OK')


def run_sync_all(record, comment, log, scan_root, *, force=False):
    """Workflow sans dialogue : fetch live, controler l'avance, puis GitSink.

    Les remotes non conformes, branches non suivies, depots en retard et erreurs
    sont refuses. Aucun pull, merge, force push ou changement de configuration.
    """
    path = Path(record['local_path'])
    name = record['github_repo']
    if (not record.get('selected_for_execution')
            or not record.get('fetch_allowed')
            or not json_execution_candidate(record)
            or not is_within(path, scan_root)):
        log(f'SYNC ALL BLOQUE {name}: autorisation ou chemin non conforme')
        return 'BLOQUE_AUTORISATION'

    direct, _, _ = remote_direct_state(path, name)
    if not direct or not marker_kind(path):
        log(f'SYNC ALL BLOQUE {name}: origin non conforme')
        return 'BLOQUE_RECONTROLE'
    if normalize_path(git_read(path, 'rev-parse', '--show-toplevel')) != normalize_path(path):
        log(f'SYNC ALL BLOQUE {name}: racine Git non conforme')
        return 'BLOQUE_RACINE_GIT'

    result = fetch_origin(record, log, scan_root)
    if result != 'FETCH_OK':
        return result
    branch = git_read(path, 'branch', '--show-current')
    upstream = git_read(path, 'rev-parse', '--abbrev-ref', '--symbolic-full-name', '@{upstream}')
    if (not branch or not re.fullmatch(r'[A-Za-z0-9_./-]+', branch)
            or upstream != 'origin/' + branch):
        log(f'SYNC ALL IGNORE {name}: branche amont origin/<branche> absente ou differente')
        return 'BLOQUE_AMONT'
    # Un refspec ou mode mirror explicite peut pousser d'autres branches.
    if (git_read(path, 'config', '--get-all', 'remote.origin.push')
            or git_read(path, 'config', '--bool', 'remote.origin.mirror') == 'true'
            or git_read(path, 'config', '--get', 'remote.pushDefault') not in ('', 'origin')
            or git_read(path, 'config', '--get', f'branch.{branch}.pushRemote') not in ('', 'origin')):
        log(f'SYNC ALL BLOQUE {name}: refspec push ou miroir personnalise')
        return 'BLOQUE_REFSPEC'

    # Recontrole des remotes et de la branche apres le fetch.
    direct, _, _ = remote_direct_state(path, name)
    if not direct or git_read(path, 'branch', '--show-current') != branch:
        log(f'SYNC ALL BLOQUE {name}: origin/branche a change pendant le controle')
        return 'BLOQUE_RECONTROLE'
    fresh = inspect_git_sync(path)
    behind = fresh.get('sync_behind')
    ahead = fresh.get('sync_ahead')
    if fresh.get('sync_upstream') != upstream or ahead is None or behind is None:
        log(f'SYNC ALL BLOQUE {name}: ecart Git distant impossible a etablir')
        return 'BLOQUE_ECART_INCONNU'
    if behind != 0:
        log(f'SYNC ALL IGNORE {name}: {behind} commit(s) distant(s) a integrer; pas de push force')
        return 'BLOQUE_RETARD_DISTANT'
    if not force and not fresh.get('sync_dirty') and ahead == 0:
        log(f'SYNC ALL IGNORE {name}: aucun changement apres verification')
        return 'SAUTE_PROPRE'

    if not record.get('execution_allowed') or not batch_is_failfast(path / TARGET_FILE):
        log(f'SYNC ALL BLOQUE {name}: fetch OK, GitSink.bat absent/non conforme')
        return 'BLOQUE_BATCH'
    if force and not fresh.get('sync_dirty') and ahead == 0:
        log(f'FORCE GITSINK {name}: depot propre; tentative explicite du batch.')
    log(f'SYNC ALL PUSH {name}: changements={fresh["sync_change_count"]}, avance={ahead}')
    result = run_gitsink(record, comment, log, scan_root, non_interactive=True)
    if force and not fresh.get('sync_dirty') and ahead == 0 and result.startswith('ECHEC_CODE_'):
        log(f'FORCE GITSINK {name}: batch non-zero sur depot initialement propre; '
            'verifier le journal (un git commit sans changement peut retourner 1). '
            'Le code retour reel est conserve.')
    return result


class GitSinkRunnerApp:
    def __init__(self, root):
        self.root = root
        root.title('GitSink Runner V8.6 — Sync / Fetch / Force GitSink')
        root.geometry('1550x900')
        root.minsize(940, 620)
        self.folder_var = tk.StringVar(value=os.fspath(DEFAULT_ROOT))
        self.json_var = tk.StringVar(value=os.fspath(find_json(DEFAULT_ROOT)))
        self.dry_run_var = tk.BooleanVar(value=True)
        self.allow_historical_var = tk.BooleanVar(value=False)
        self.workers_var = tk.IntVar(value=DEFAULT_WORKERS)
        self.message_var = tk.StringVar(value=DEFAULT_COMMIT_MESSAGE)
        self.running = False
        self.last_inventory = []
        self.last_inventory_source = ''
        self.last_inventory_root = ''
        self.last_preflight_mode = ''
        self._record_by_iid = {}
        self._iid_by_identity = {}
        self._history_dir = execution_report_directory()
        self._history = load_execution_history(self._history_dir)
        self._ui_queue = queue.SimpleQueue()
        self._build_ui()
        self.root.after(LOG_REFRESH_MS, self._drain_queue)

    def _build_ui(self):
        main = ttk.Frame(self.root, padding=10)
        main.pack(fill='both', expand=True)

        roots = ttk.LabelFrame(main, text='1. Source et racine', padding=8)
        roots.pack(fill='x')
        row1 = ttk.Frame(roots); row1.pack(fill='x', pady=2)
        ttk.Label(row1, text='Racine locale', width=17).pack(side='left')
        ttk.Entry(row1, textvariable=self.folder_var).pack(side='left', fill='x', expand=True, padx=6)
        ttk.Button(row1, text='Choisir...', command=self.choose_root).pack(side='left')
        row2 = ttk.Frame(roots); row2.pack(fill='x', pady=2)
        ttk.Label(row2, text='JSON kOA', width=17).pack(side='left')
        ttk.Entry(row2, textvariable=self.json_var).pack(side='left', fill='x', expand=True, padx=6)
        ttk.Button(row2, text='Auto', command=self.auto_json).pack(side='left', padx=(0, 5))
        ttk.Button(row2, text='Choisir...', command=self.choose_json).pack(side='left')

        opts = ttk.LabelFrame(main, text='2. Options (lecture seule par defaut)', padding=8)
        opts.pack(fill='x', pady=(8, 0))
        line = ttk.Frame(opts); line.pack(fill='x')
        ttk.Checkbutton(line, text='Simulation — ne lancer aucun batch',
                        variable=self.dry_run_var).pack(side='left')
        ttk.Label(line, text='Paralleles :').pack(side='left', padx=(8, 4))
        ttk.Spinbox(line, from_=1, to=16, width=3, textvariable=self.workers_var).pack(side='left')
        ttk.Checkbutton(line, text='Autoriser explicitement les dossiers historiques (01/02)',
                        variable=self.allow_historical_var).pack(side='left', padx=(14, 0))
        line2 = ttk.Frame(opts); line2.pack(fill='x', pady=(6, 0))
        ttk.Label(line2, text='Message Git :').pack(side='left')
        ttk.Entry(line2, textvariable=self.message_var, width=30).pack(side='left', padx=8)
        self.start_button = ttk.Button(line2, text='Verifier / executer la selection', command=self.start)
        self.start_button.pack(side='right')
        self.scan_button = ttk.Button(line2, text='Audit complet (lecture seule)',
                                      command=self.scan_repos)
        self.scan_button.pack(side='right', padx=(0, 10))
        self.select_all_button = ttk.Button(line2, text='Selectionner tous les PRET',
                                            command=self.select_all_ready)
        self.select_all_button.pack(side='right', padx=(0, 10))
        self.select_pending_button = ttk.Button(
            line2, text='Selectionner les changements a pousser',
            command=self.select_push_pending)
        self.select_pending_button.pack(side='right', padx=(0, 10))

        quick = ttk.Frame(opts); quick.pack(fill='x', pady=(9, 0))
        self.sync_all_button = ttk.Button(
            quick, text='SYNC ALL — fetch et pousser', command=self.sync_all)
        self.sync_all_button.pack(side='left')
        self.fetch_all_button = ttk.Button(
            quick, text='FETCH ALL — verifier GitHub', command=self.fetch_all)
        self.fetch_all_button.pack(side='left', padx=(10, 0))
        self.force_all_button = ttk.Button(
            quick, text='FORCE GITSINK ALL — tenter meme si propre', command=self.force_all)
        self.force_all_button.pack(side='left', padx=(10, 0))
        ttk.Label(opts, text='SYNC / FORCE : fetch avant batch, pas de force-push demande par le Runner. '
                  'FETCH ALL : aucun commit ni push. Ces boutons sont independants de Simulation.',
                  foreground='#8A5412').pack(anchor='w', pady=(4, 0))

        message = ('Les registres kOA et le catalogue GitHub ne valent pas permission de publier. '
                   'Tous les registres et checkouts sont observes. SYNC ALL fetch puis cible les modifications; '
                   'FORCE tente aussi les depots propres. FETCH ALL ne lance aucun batch. '
                   'En mode manuel : 1) Simuler, 2) selectionner explicitement les lignes PRET (Ctrl/Maj), '
                   '3) decocher Simulation pour executer seulement cette selection. '
                   'Une selection du tableau est une autorisation explicite, pas une execution. '
                   'Preparation, Synchro Git et Dernier batch sont independants. '
                   'La synchro utilise le suivi amont local; la colonne Fetch indique son actualisation pendant cette operation. '
                   'Hors C0 : verification publique live obligatoire; confirmation avant envoi global.')
        ttk.Label(main, text=message, wraplength=1250, foreground='#8A5412').pack(fill='x', pady=(8, 6))

        self.sync_overview_var = tk.StringVar(value='Aucun audit effectue : lancer la simulation.')
        ttk.Label(main, textvariable=self.sync_overview_var,
                  font=('Segoe UI', 10, 'bold')).pack(fill='x', pady=(0, 5))

        inventory_frame = ttk.LabelFrame(main, text='3. Inventaire : diagnostic en clair, independant des couleurs', padding=5)
        inventory_frame.pack(fill='both', expand=True)
        cols = ('repo', 'diagnostic', 'pourquoi', 'etat', 'sync', 'fetch', 'action', 'selection', 'dernier_batch', 'date_batch',
                'statut_json', 'source', 'catalogue', 'categorie', 'origin', 'chemin', 'suggestion')
        self.tree = ttk.Treeview(inventory_frame, columns=cols, show='headings', height=13, selectmode='extended')
        settings = [
            ('repo', 'GitHub / depot', 242),
            ('diagnostic', 'Diagnostic visible', 170),
            ('pourquoi', 'Pourquoi ? / Action', 450),
            ('etat', 'Preparation', 96),
            ('sync', 'Synchro Git (refs locales)', 194),
            ('fetch', 'Fetch courant', 150),
            ('action', 'Action courante', 195),
            ('selection', 'Selection', 100),
            ('dernier_batch', 'Dernier batch Runner', 215),
            ('date_batch', 'Date dernier batch', 152),
            ('statut_json', 'Statut du JSON', 160),
            ('source', 'Source', 120),
            ('catalogue', 'Catalogue GitHub', 145),
            ('categorie', 'Rangement local', 160),
            ('origin', 'Origin / URL', 250),
            ('chemin', 'Chemin JSON kOA / chemin trouve', 390),
            ('suggestion', 'Suggestion de chemin (non appliquee)', 340),
        ]
        for key, header, width in settings:
            self.tree.heading(key, text=header)
            self.tree.column(key, width=width, minwidth=70,
                             stretch=(key in ('chemin', 'suggestion')))
        self.tree.bind('<Double-1>', self.show_selected_details)
        self.tree.bind('<<TreeviewSelect>>', self._on_tree_selection)
        self.tree.tag_configure('ok', foreground='#087A37')
        self.tree.tag_configure('historical', foreground='#A35B00')
        self.tree.tag_configure('warning', foreground='#A35B00')
        self.tree.tag_configure('error', foreground='#AA2828')
        sv = ttk.Scrollbar(inventory_frame, orient='vertical', command=self.tree.yview)
        sh = ttk.Scrollbar(inventory_frame, orient='horizontal', command=self.tree.xview)
        self.tree.configure(yscrollcommand=sv.set, xscrollcommand=sh.set)
        self.tree.grid(row=0, column=0, sticky='nsew')
        sv.grid(row=0, column=1, sticky='ns')
        sh.grid(row=1, column=0, sticky='ew')
        inventory_frame.grid_columnconfigure(0, weight=1)
        inventory_frame.grid_rowconfigure(0, weight=1)

        logs = ttk.LabelFrame(main, text='Journal', padding=5)
        logs.pack(fill='both', expand=True, pady=(8, 0))
        self.log_text = tk.Text(logs, height=9, wrap='word', state='disabled', font=('Consolas', 9))
        log_bar = ttk.Scrollbar(logs, orient='vertical', command=self.log_text.yview)
        self.log_text.pack(side='left', fill='both', expand=True)
        log_bar.pack(side='right', fill='y')
        self.log_text.configure(yscrollcommand=log_bar.set)
        footer = ttk.Frame(main); footer.pack(fill='x', pady=(6, 0))
        self.summary_var = tk.StringVar(value='SYNC ALL : verifier et pousser apres confirmation ; commencer par un audit complet.')
        ttk.Label(footer, textvariable=self.summary_var).pack(side='left')
        ttk.Button(footer, text='Effacer le log', command=self.clear_log).pack(side='right', padx=(6, 0))
        ttk.Button(footer, text='Fermer', command=self.root.destroy).pack(side='right')

    def choose_root(self):
        directory = filedialog.askdirectory(title='Choisir la racine locale',
                                             initialdir=self.folder_var.get() or os.fspath(DEFAULT_ROOT))
        if directory:
            self.folder_var.set(directory)
            self.auto_json()

    def auto_json(self):
        self.json_var.set(os.fspath(find_json(self.folder_var.get().strip() or DEFAULT_ROOT)))

    def choose_json(self):
        file_path = filedialog.askopenfilename(
            title='Choisir docs/inventory/repositories.json de kOA',
            filetypes=[('JSON', '*.json'), ('Tous les fichiers', '*.*')],
        )
        if file_path:
            self.json_var.set(file_path)

    def log(self, text):
        self._ui_queue.put(('log', f"[{datetime.now().strftime('%H:%M:%S')}] {text}\n"))

    def _drain_queue(self):
        log_lines = []
        while True:
            try:
                action, data = self._ui_queue.get_nowait()
            except queue.Empty:
                break
            if action == 'log':
                log_lines.append(data)
            elif action == 'row':
                rec = data
                tag = result_tag(rec)
                diagnostic, explanation = describe_visible_status(rec)
                iid = self.tree.insert('', 'end', values=(
                    rec['github_repo'], diagnostic, explanation, rec['check_status'], rec['sync_status'],
                    rec.get('fetch_result') or '—', result_display(rec['run_result']),
                    'OUI (execution)' if rec['selected_for_execution'] else '—',
                    result_display(rec['last_run_result']), rec['last_run_at'],
                    rec['inventory_status'], rec['inventory_source'], rec['catalog_state'], rec['path_category'],
                    rec['origin_url'], rec['local_path'], rec['suggested_path'],
                ), tags=(tag,))
                self._record_by_iid[iid] = rec
                self._iid_by_identity[identity_key(rec)] = iid
            elif action == 'action_update':
                key, result, fetch_result, fetch_at = data
                iid = self._iid_by_identity.get(key)
                if iid and self.tree.exists(iid):
                    rec = self._record_by_iid[iid]
                    rec['run_result'] = result
                    rec['fetch_result'] = fetch_result
                    rec['fetch_at'] = fetch_at
                    self.tree.set(iid, 'action', result_display(result))
                    self.tree.set(iid, 'fetch', fetch_result or '—')
                    diagnostic, explanation = describe_visible_status(rec)
                    self.tree.set(iid, 'diagnostic', diagnostic)
                    self.tree.set(iid, 'pourquoi', explanation)
                    self.tree.item(iid, tags=(result_tag(rec),))
            elif action == 'run_update':
                key, result, when = data
                iid = self._iid_by_identity.get(key)
                if iid and self.tree.exists(iid):
                    rec = self._record_by_iid[iid]
                    rec['last_run_result'] = result
                    if when:
                        rec['last_run_at'] = when
                    self.tree.set(iid, 'dernier_batch', result_display(result))
                    self.tree.set(iid, 'date_batch', rec['last_run_at'])
                    diagnostic, explanation = describe_visible_status(rec)
                    self.tree.set(iid, 'diagnostic', diagnostic)
                    self.tree.set(iid, 'pourquoi', explanation)
                    self.tree.item(iid, tags=(result_tag(rec),))
                    self._update_status_overview()
            elif action == 'sync_update':
                key, state = data
                iid = self._iid_by_identity.get(key)
                if iid and self.tree.exists(iid):
                    rec = self._record_by_iid[iid]
                    rec.update(state)
                    self.tree.set(iid, 'sync', rec['sync_status'])
                    diagnostic, explanation = describe_visible_status(rec)
                    self.tree.set(iid, 'diagnostic', diagnostic)
                    self.tree.set(iid, 'pourquoi', explanation)
                    self.tree.item(iid, tags=(result_tag(rec),))
                    self._update_status_overview()
            elif action == 'summary':
                self.summary_var.set(data)
                self._update_status_overview()
            elif action == 'done':
                self._update_status_overview()
                self.running = False
                self.start_button.configure(state='normal')
                self.scan_button.configure(state='normal')
                self.select_all_button.configure(state='normal')
                self.select_pending_button.configure(state='normal')
                self.sync_all_button.configure(state='normal')
                self.fetch_all_button.configure(state='normal')
                self.force_all_button.configure(state='normal')
        if log_lines:
            self.log_text.configure(state='normal')
            self.log_text.insert('end', ''.join(log_lines))
            self.log_text.see('end')
            self.log_text.configure(state='disabled')
        self.root.after(LOG_REFRESH_MS, self._drain_queue)

    def _update_status_overview(self):
        self.sync_overview_var.set(sync_dashboard_text(self._record_by_iid.values()))

    def show_selected_details(self, event=None):
        chosen = self.tree.selection()
        if not chosen:
            return
        record = self._record_by_iid.get(chosen[0])
        if not record:
            return
        diagnostic, explanation = describe_visible_status(record)
        examples = record.get('sync_file_examples') or []
        preview = ('\n'.join(examples) if examples else '(aucun changement repertorie)')
        remaining = max(0, int(record.get('sync_change_count') or 0) - len(examples))
        if remaining:
            preview += f'\n... et {remaining} autre(s) changement(s)'
        details = (
            'Depot: ' + record['github_repo'] + '\n'
            + 'DIAGNOSTIC : ' + diagnostic + '\n'
            + 'POURQUOI : ' + explanation + '\n'
            + 'Changements Git concrets (porcelain) :\n' + preview + '\n\n'
            + 'Source: ' + record['inventory_source'] + '\n'
            + 'Catalogue: ' + record['catalog_state'] + '\n'
            + 'Fetch autorise: ' + str(record['fetch_allowed']) + '\n'
            + 'Preparation: ' + record['check_status'] + '\n'
            + 'Selection pour execution courante: ' + str(record['selected_for_execution']) + '\n'
            + 'Synchro Git (refs locales): ' + record['sync_status'] + '\n'
            + 'Fetch courant: ' + (record.get('fetch_result') or '(aucun)') + '\n'
            + 'Date du fetch: ' + (record.get('fetch_at') or '(aucun)') + '\n'
            + 'Action courante: ' + result_display(record['run_result']) + '\n'
            + 'Details synchro: ' + record['sync_details'] + '\n'
            + 'Branche amont: ' + (record['sync_upstream'] or '(absente)') + '\n'
            + 'Dernier scan Git: ' + (record['sync_checked_at'] or '(inconnu)') + '\n'
            + 'Dernier batch Runner: ' + result_display(record['last_run_result']) + '\n'
            + 'Date du dernier batch: ' + (record['last_run_at'] or 'inconnue') + '\n'
            + 'Rangement local: ' + record['path_category'] + '\n'
            + 'Cause: ' + record['reason'] + '\n'
            + 'Origin: ' + record['origin_url'] + '\n'
            + 'Controle origin: ' + record['origin_check'] + '\n'
            + 'Canonique: ' + record['origin_canonical'] + '\n'
            + 'Batch present: ' + str(record['has_gitsink']) + '\n'
            + 'Batch verifie: ' + str(record['gitsink_checked']) + '\n'
            + 'Chemin JSON/trouve: ' + record['local_path'] + '\n'
            + 'Suggestion: ' + record['suggested_path'] + '\n'
            + 'Indice: ' + record['suggestion_source']
        )
        self._open_diagnostic_window(details)

    def _open_diagnostic_window(self, details):
        """Fenetre defilante: les noms de fichiers restent visibles et copiables."""
        dialog = tk.Toplevel(self.root)
        dialog.title('GitSink - diagnostic et fichiers modifies')
        dialog.geometry('980x620')
        dialog.minsize(620, 390)
        outer = ttk.Frame(dialog, padding=10)
        outer.pack(fill='both', expand=True)
        ttk.Label(outer, text='Motif du statut et modifications observees (lecture seule)',
                  font=('Segoe UI', 11, 'bold')).pack(anchor='w', pady=(0, 8))
        viewport = ttk.Frame(outer)
        viewport.pack(fill='both', expand=True)
        detail_text = tk.Text(viewport, wrap='none', font=('Consolas', 10),
                              undo=False, state='normal')
        vertical = ttk.Scrollbar(viewport, orient='vertical', command=detail_text.yview)
        horizontal = ttk.Scrollbar(viewport, orient='horizontal', command=detail_text.xview)
        detail_text.configure(yscrollcommand=vertical.set, xscrollcommand=horizontal.set)
        detail_text.grid(row=0, column=0, sticky='nsew')
        vertical.grid(row=0, column=1, sticky='ns')
        horizontal.grid(row=1, column=0, sticky='ew')
        viewport.rowconfigure(0, weight=1)
        viewport.columnconfigure(0, weight=1)
        detail_text.insert('1.0', details)
        detail_text.configure(state='disabled')
        actions = ttk.Frame(outer)
        actions.pack(fill='x', pady=(8, 0))
        def copy_details():
            self.root.clipboard_clear()
            self.root.clipboard_append(details)
        ttk.Button(actions, text='Copier le diagnostic', command=copy_details).pack(side='left')
        ttk.Button(actions, text='Fermer', command=dialog.destroy).pack(side='right')
        dialog.focus_set()

    def _on_tree_selection(self, event=None):
        if self.running:
            return
        chosen = set(self.tree.selection())
        for iid in self.tree.get_children():
            self.tree.set(iid, 'selection', 'OUI' if iid in chosen else '—')

    def select_all_ready(self):
        """Action explicite de l'utilisateur; ne lance jamais de batch."""
        if self.running or self.last_preflight_mode != 'runner':
            messagebox.showinfo('Simulation requise',
                                'Lancer une simulation du Runner avant de selectionner.')
            return
        items = [iid for iid in self.tree.get_children()
                 if self._record_by_iid.get(iid, {}).get('execution_allowed')]
        if not items:
            messagebox.showinfo('Aucun depot PRET', 'Aucune ligne admissible disponible.')
            return
        self.tree.selection_set(items)
        self.tree.see(items[-1])
        self.log(f'SELECTION UI : {len(items)} depot(s) PRET selectionne(s) explicitement.')

    def select_push_pending(self):
        """Selection explicite des PRET avec travail local a pousser, sans retard connu."""
        if self.running or self.last_preflight_mode != 'runner':
            messagebox.showinfo('Simulation requise',
                                'Lancer une simulation du Runner avant de selectionner.')
            return
        items = [iid for iid in self.tree.get_children()
                 if sync_can_push(self._record_by_iid.get(iid, {}))]
        if not items:
            messagebox.showinfo('Aucun changement a pousser',
                                'Aucun depot PRET avec modifications locales ou commits '
                                'a pousser (suivi Git local).')
            return
        self.tree.selection_set(items)
        self.tree.see(items[-1])
        self.log(f'SELECTION UI : {len(items)} depot(s) avec changements a pousser. '
                 'Aucun batch lance. Selection a confirmer avant execution.')

    def clear_log(self):
        self.log_text.configure(state='normal')
        self.log_text.delete('1.0', 'end')
        self.log_text.configure(state='disabled')

    def start(self):
        if self.running:
            return
        root_path = Path(self.folder_var.get().strip())
        json_path = Path(self.json_var.get().strip())
        if not root_path.is_dir():
            messagebox.showerror('Racine introuvable', f'La racine n\'existe pas :\n{root_path}')
            return
        if not json_path.is_file():
            messagebox.showerror(
                'JSON kOA introuvable',
                'Le Runner ne se rabattra pas sur une liste interne.\n\n'
                'Choisir le vrai fichier :\n'
                'C:\\mycode\\kOA_Digital_Ecosystem\\kOA_Digital_Ecosystem\\docs\\inventory\\repositories.json'
                '\n\nSi tu as juste le ZIP propose, copie d\'abord le JSON a son emplacement local.',
            )
            return
        try:
            workers = min(16, max(1, int(self.workers_var.get())))
        except (ValueError, tk.TclError):
            workers = DEFAULT_WORKERS
        comment = self.message_var.get().strip() or DEFAULT_COMMIT_MESSAGE
        if not re.fullmatch(r'[A-Za-z0-9À-ÿ _.-]{1,100}', comment):
            messagebox.showerror('Message invalide', 'Utiliser 1 a 100 caracteres : lettres, chiffres, espaces, tiret, point ou souligne.')
            return
        dry_run = self.dry_run_var.get()
        selected_keys = set()
        allow_historical = self.allow_historical_var.get()
        if not dry_run:
            if (self.last_preflight_mode != 'runner'
                    or self.last_inventory_source != normalize_path(json_path)
                    or self.last_inventory_root != normalize_path(root_path)):
                messagebox.showerror('Simulation requise',
                                     'Lancer une simulation avec ce JSON et cette racine avant de selectionner des depots.')
                return
            chosen = [self._record_by_iid.get(iid) for iid in self.tree.selection()]
            chosen = [rec for rec in chosen if rec is not None]
            if not chosen:
                messagebox.showerror('Selection requise',
                                     'Aucun depot selectionne. Selectionner les lignes PRET (Ctrl/Maj).')
                return
            invalid = [rec['github_repo'] for rec in chosen if not rec['execution_allowed']]
            if invalid:
                messagebox.showerror('Selection non admissible',
                                     'Ces depots ne sont pas PRET :\n' + '\n'.join(invalid[:20]))
                return
            historical = [rec['github_repo'] for rec in chosen
                          if rec['path_category'] == 'RANGEMENT_HISTORIQUE']
            if historical and not self.allow_historical_var.get():
                messagebox.showerror('Dossiers historiques proteges',
                                     'Cette selection comprend des depots dans 01-Text_Based_Git ou '
                                     '02-Experimental. Ils sont bloques par defaut.\n\n'
                                     + '\n'.join(historical[:20])
                                     + '\n\nPour les inclure, activer la case distincte avant execution.')
                return
            selected_keys = {identity_key(rec) for rec in chosen}

            accepted = messagebox.askyesno(
                'Confirmation — ENVOI GITHUB POSSIBLE',
                'Le mode execution peut faire git add --all, git commit et git push '
                'SEULEMENT dans les ' + str(len(selected_keys)) + ' depot(s) selectionne(s) :\n'
                + '\n'.join(rec['github_repo'] for rec in chosen[:18])
                + ('\n... liste tronquee' if len(chosen) > 18 else '') + '\n\n'
                'Les scripts non fail-fast seront refuses.\n'
                'As-tu verifie les secrets, les changements et les .gitignore ?\n\n'
                'Lancer reellement ?', icon='warning', default='no',
            )
            if not accepted:
                return
        self.tree.delete(*self.tree.get_children())
        self._record_by_iid.clear()
        self._iid_by_identity.clear()
        self.last_inventory = []
        self.running = True
        self.start_button.configure(state='disabled')
        self.scan_button.configure(state='disabled')
        self.select_all_button.configure(state='disabled')
        self.select_pending_button.configure(state='disabled')
        self.sync_all_button.configure(state='disabled')
        self.fetch_all_button.configure(state='disabled')
        self.force_all_button.configure(state='disabled')
        threading.Thread(
            target=self.process, args=(root_path, json_path, dry_run,
                                       False, workers, comment, 'runner', selected_keys, allow_historical), daemon=True,
        ).start()

    def sync_all(self):
        self.start_quick('sync_all')

    def fetch_all(self):
        self.start_quick('fetch_all')

    def force_all(self):
        self.start_quick('force_all')

    def start_quick(self, mode):
        """Actions directes; SYNC et FORCE demandent une confirmation explicite."""
        if self.running:
            return
        scan_root = Path(self.folder_var.get().strip())
        json_path = Path(self.json_var.get().strip())
        if not scan_root.is_dir() or not json_path.is_file():
            messagebox.showerror('Source introuvable',
                                 'Verifier la racine locale et docs/inventory/repositories.json.')
            return
        try:
            workers = min(16, max(1, int(self.workers_var.get())))
        except (ValueError, tk.TclError):
            workers = DEFAULT_WORKERS
        comment = self.message_var.get().strip() or DEFAULT_COMMIT_MESSAGE
        if not re.fullmatch(r'[A-Za-z0-9À-ÿ _.-]{1,100}', comment):
            messagebox.showerror('Message invalide', 'Message de commit invalide (1 a 100 caracteres).')
            return
        if mode in ('force_all', 'sync_all') and not messagebox.askyesno(
                'SYNC / FORCE ALL — envoi GitHub possible',
                'Inclure les checkouts publics du compte (C0, compagnons, autres et wikis) ?\n\n'
                'Les depots hors registre sont inclus si leur identite publique est verifiee. '
                'FORCE tente aussi les depots propres. Aucun clone automatique.\n\n'
                'Un fetch et les controles de securite restent obligatoires. '
                'Les depots en retard, non conformes ou historiques non autorises sont bloques.\n'
                'Le batch peut ajouter, committer et pousser des fichiers vers GitHub. '
                'Verifier les secrets et .gitignore. Le Runner ne demande aucun git push --force.\n\n'
                'Confirmer la tentative globale ?', icon='warning', default='no'):
            return
        self.tree.delete(*self.tree.get_children())
        self._record_by_iid.clear()
        self._iid_by_identity.clear()
        self.last_inventory = []
        self.running = True
        self.start_button.configure(state='disabled')
        self.scan_button.configure(state='disabled')
        self.select_all_button.configure(state='disabled')
        self.select_pending_button.configure(state='disabled')
        self.sync_all_button.configure(state='disabled')
        self.fetch_all_button.configure(state='disabled')
        self.force_all_button.configure(state='disabled')
        threading.Thread(
            target=self.process,
            args=(scan_root, json_path, False, False, workers, comment,
                  mode, None, self.allow_historical_var.get()),
            daemon=True,
        ).start()

    def scan_repos(self):
        """Scan sur demande. Meme si execution est cochee : jamais de batch lance."""
        if self.running:
            return
        scan_root = Path(self.folder_var.get().strip())
        json_path = Path(self.json_var.get().strip())
        if not scan_root.is_dir():
            messagebox.showerror('Racine introuvable', f'La racine n\'existe pas :\n{scan_root}')
            return
        if not json_path.is_file():
            messagebox.showerror('Inventaire kOA introuvable',
                                 'Selectionner docs/inventory/repositories.json du framework kOA.\n'
                                 'Aucune liste parallele ne sera creee.')
            return
        self.dry_run_var.set(True)
        self.tree.delete(*self.tree.get_children())
        self._record_by_iid.clear()
        self._iid_by_identity.clear()
        self.last_inventory = []
        self.running = True
        self.start_button.configure(state='disabled')
        self.scan_button.configure(state='disabled')
        self.select_all_button.configure(state='disabled')
        self.select_pending_button.configure(state='disabled')
        self.sync_all_button.configure(state='disabled')
        self.fetch_all_button.configure(state='disabled')
        self.force_all_button.configure(state='disabled')
        threading.Thread(target=self.process,
                         args=(scan_root, json_path, True, True, 1, '', 'scan', set()),
                         daemon=True).start()

    def process(self, scan_root, json_path, dry_run, discover, workers, comment, mode='runner', selected_keys=None, allow_historical=False):
        try:
            self.log('=' * 72)
            self.log(f'REGISTRE C0 : {json_path} (et registres supplementaires)')
            self.log(f'Racine           : {scan_root}')
            quick_mode = mode in ('sync_all', 'force_all', 'fetch_all')
            mode_label = {'sync_all': 'SYNC ALL', 'force_all': 'FORCE GITSINK ALL',
                          'fetch_all': 'FETCH ALL', 'scan': 'SCAN LOCAL'}.get(mode, 'SIMULATION' if dry_run else 'EXECUTION')
            self.log('MODE             : ' + mode_label)
            validate_inventory_source(json_path, scan_root)
            catalog = public_catalog(self.log)
            entries, total_markers = load_full_inventory(json_path, scan_root, catalog, self.log)
            self.log(f'Lignes dans le perimetre complet : {len(entries)}')
            self.log('Mode identite : DIRECT uniquement. Catalogue public live obligatoire. Alias/redirections interdits.')
            if not any(e.get('scope') == APPROVED_SCOPE for e in entries):
                self.log('ATTENTION : ancien JSON sans scope=PUBLIC. Aucune execution ne sera autorisee.')
                self.log('Appliquer le JSON reconcilie a kOA avant toute synchronisation.')
            records = []
            for index, entry in enumerate(entries, 1):
                record = inspect_entry(entry, scan_root)
                records.append(record)
                if index % 20 == 0:
                    self.log(f'Verifies : {index}/{len(entries)}')
            enforce_unique_paths(records)
            enforce_unique_identities(records)
            total_suggestions = 0
            extras = [r for r in records if r['inventory_source'] in ('LOCAL_OWNER', 'WIKI_LOCAL', 'LOCAL_AUTRE')]
            for rec in records:
                previous = self._history.get(run_history_key(rec['github_repo'], rec['local_path']))
                if previous:
                    rec['last_run_result'] = previous['result']
                    rec['last_run_at'] = previous['at']
            stats = Counter(x['check_status'] for x in records)
            self.log('Statuts : ' + ' | '.join(f'{k}={v}' for k, v in sorted(stats.items())))
            sync_counts = Counter(r['sync_status'] for r in records)
            self.log('TABLEAU : ' + sync_dashboard_text(records))
            self.log('Synchro Git (suivi local, sans fetch) : ' +
                     ' | '.join(f'{k}={v}' for k, v in sorted(sync_counts.items())))
            for rec in records:
                if rec['sync_status'] not in ('PROPRE (CACHE)', 'NON VERIFIE'):
                    self.log(f"SYNC {rec['github_repo']}: {rec['sync_status']} "
                             f"(modifs={rec['sync_change_count']}, "
                             f"avance={rec['sync_ahead']}, retard={rec['sync_behind']})")
            eligible = [x for x in records if x['execution_allowed']]
            selected_keys = selected_keys or set()
            if quick_mode:
                allowed = [rec for rec in records if rec.get('fetch_allowed')
                           and (allow_historical or rec['path_category'] != 'RANGEMENT_HISTORIQUE')]
                for rec in allowed:
                    rec['selected_for_execution'] = mode != 'fetch_all'
                self.log(f'{mode_label} : {len(allowed)} depot(s) candidats.')
                for rec in records:
                    if not rec.get('fetch_allowed'):
                        self.log(f"{mode_label} IGNORE {rec['github_repo']}: {rec['check_status']} — {rec['reason']}")
                    elif (rec['path_category'] == 'RANGEMENT_HISTORIQUE' and not allow_historical):
                        self.log(f"{mode_label} IGNORE {rec['github_repo']}: dossier historique protege")
            else:
                allowed = ([rec for rec in eligible if identity_key(rec) in selected_keys
                            and (allow_historical or rec['path_category'] != 'RANGEMENT_HISTORIQUE')]
                           if not dry_run else [])
                if not dry_run:
                    requested = selected_keys
                    actual = {identity_key(rec) for rec in allowed}
                    if actual != requested:
                        self.log("BLOQUE : au moins un depot selectionne a change ou n'est plus eligible.")
                        self.log('Recommencer la simulation ou confirmer le perimetre historique; aucun batch ne sera execute.')
                        allowed = []
                    else:
                        for rec in allowed:
                            rec['selected_for_execution'] = True
            self.log(f'Techniquement PRET selon JSON + controles : {len(eligible)} depot(s)')
            self.log(f'{mode_label} : {len(allowed)} depot(s) retenus')
            self.log(f'Rangements historiques parmi les PRET : '
                     f"{sum(x['path_category'] == 'RANGEMENT_HISTORIQUE' for x in eligible)}")
            for rec in records:
                self._ui_queue.put(('row', dict(rec)))
            for r in eligible:
                if r['selected_for_execution']:
                    self.log(f"PRET (SELECTIONNE POUR EXECUTION) {r['github_repo']} -> {r['local_path']}")
                elif mode == 'fetch_all' and r in allowed:
                    self.log(f"PRET (FETCH SEUL) {r['github_repo']} -> {r['local_path']}")
                else:
                    self.log(f"PRET (NON AUTORISE SANS SELECTION) {r['github_repo']} -> {r['local_path']}")
            if dry_run:
                self.log('Lecture seule terminee : aucun batch, commit ou push effectue.')
            elif not allowed:
                self.log(f'{mode_label} : aucun depot candidat; aucune operation lancee.')
            else:
                # Seuls les checkouts publics verifies et sans ambiguite entrent dans le pool.
                parallel = min(workers, len(allowed))
                self.log(f'{mode_label} : '
                         f'{len(allowed)} depot(s) candidats, {parallel} simultane(s).')
                for record in allowed:
                    self._ui_queue.put(('action_update', (identity_key(record), 'EN_ATTENTE', '', '')))

                def run_and_mark(record):
                    self._ui_queue.put(('action_update', (identity_key(record), 'EN_COURS', '', '')))
                    if mode == 'fetch_all':
                        return fetch_origin(record, self.log, scan_root)
                    if mode in ('sync_all', 'force_all'):
                        return run_sync_all(record, comment, self.log, scan_root, force=mode == 'force_all')
                    return run_sync_all(record, comment, self.log, scan_root, force=True)

                with ThreadPoolExecutor(max_workers=parallel, thread_name_prefix='koa-gitsink') as pool:
                    pending = {pool.submit(run_and_mark, record): record for record in allowed}
                    for future in as_completed(pending):
                        record = pending[future]
                        try:
                            record['run_result'] = future.result()
                        except Exception as exc:
                            record['run_result'] = 'ERREUR_INTERNE'
                            self.log(f"ERREUR INTERNE {record['github_repo']}: {exc}")
                        completed_at = datetime.now().isoformat(timespec='seconds')
                        sync_after = inspect_git_sync(Path(record['local_path']))
                        record.update(sync_after)
                        self._ui_queue.put(('sync_update', (identity_key(record), sync_after)))
                        self._ui_queue.put(('action_update', (identity_key(record),
                            record['run_result'], record.get('fetch_result', ''), record.get('fetch_at', ''))))
                        # Un fetch seul ou un depot saute ne doit jamais effacer le dernier batch.
                        if mode != 'fetch_all' and (record['run_result'].startswith(('SUCCES_CODE_', 'ECHEC_CODE_', 'TIMEOUT_300S'))):
                            record['last_run_result'] = record['run_result']
                            record['last_run_at'] = completed_at
                            key = run_history_key(record['github_repo'], record['local_path'])
                            self._history[key] = {
                                'repo': record['github_repo'], 'local_path': record['local_path'],
                                'result': record['run_result'], 'at': completed_at,
                            }
                            self._ui_queue.put(('run_update', (identity_key(record),
                                                              record['run_result'], completed_at)))
                            try:
                                save_execution_history(self._history_dir, self._history)
                            except OSError as exc:
                                self.log(f'ATTENTION: historique des executions non enregistre: {exc}')
                results = Counter(x['run_result'] for x in allowed)
                self.log(f'{mode_label} RESULTATS : ' + ', '.join(f'{k}={v}' for k, v in results.items()))
            csv_path, _ = export_reports(scan_root, json_path, records, self.log)
            self.last_inventory = records
            self.last_inventory_source = normalize_path(json_path)
            self.last_inventory_root = normalize_path(scan_root)
            self.last_preflight_mode = mode if dry_run else ''
            if mode == 'scan':
                summary = (f'JSON kOA: {len(entries)} | .git: {total_markers} | '
                           f'Hors chemins JSON: {len(extras)} | Suggestions: {total_suggestions} '
                           f'| Rapports: {csv_path}')
            else:
                success_count = sum(r['last_run_result'].startswith('SUCCES_CODE_') for r in records)
                failure_count = sum(recorded_run_result(r['last_run_result']) and
                                    not r['last_run_result'].startswith('SUCCES_CODE_')
                                    for r in records)
                to_push_count = sum(sync_can_push(r) for r in records)
                if quick_mode:
                    successes = sum(r['run_result'] == ('FETCH_OK' if mode == 'fetch_all' else 'SUCCES_CODE_0') for r in allowed)
                    skipped = sum(r['run_result'] == 'SAUTE_PROPRE' for r in allowed)
                    failures = len(allowed) - successes - skipped
                    outcome = 'fetch OK' if mode == 'fetch_all' else 'batch code 0'
                    summary = (f'{mode_label} | {successes} {outcome} | {failures} bloques/erreurs | '
                               f'{skipped} sautes | {len(allowed)} candidats / {len(entries)} inventorie(s) | Rapport: {csv_path}')
                else:
                    summary = (f'JSON: {len(entries)} | PRET: {len(eligible)} | '
                               f'A pousser: {to_push_count} (suivi local) | '
                               f'Derniers batchs Runner: {success_count} succes, {failure_count} echecs | '
                               f'Selection executee: {len(allowed)} | Rapport: {csv_path}')
            self._ui_queue.put(('summary', summary))
            self.log('TERMINE.')
        except Exception as exc:
            self.log(f'ERREUR : {type(exc).__name__}: {exc}')
            self.log(traceback.format_exc())
            self._ui_queue.put(('summary', f'ECHEC: {exc}'))
        finally:
            self._ui_queue.put(('done', None))


def main():
    try:
        root = tk.Tk()
        GitSinkRunnerApp(root)
        root.mainloop()
    except Exception:
        # .pyw cache la console ; journal lisible en cas de crash.
        log_path = (Path.home() / 'Downloads' / 'GitSink_Runner_V8_6_crash.log')
        try:
            log_path.write_text(traceback.format_exc(), encoding='utf-8')
        except Exception:
            pass
        raise


if __name__ == '__main__':
    main()
