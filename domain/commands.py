"""Operating permissions and route names for the service."""
from domain import takes, exposures, white_cards, ranking_curves, edit_bundles

ALL = ('admin', 'operator', 'viewer')
TEAM = ('admin', 'operator')
ADMIN = ('admin',)

OPERATIONS = {
    'register-take': (takes.register, TEAM),
    'revise-take': (takes.revise, TEAM),
    'withdraw-take': (takes.withdraw, ADMIN),
    'browse-take': (takes.browse, ALL),
    'revisions-take': (takes.revisions, TEAM),
    'get-take': (takes.current, ALL),
    'replacement-neighborhood': (takes.evaluate, ALL),
    'register-backup-frame': (exposures.register, TEAM),
    'revise-backup-frame': (exposures.revise, TEAM),
    'withdraw-backup-frame': (exposures.withdraw, ADMIN),
    'browse-backup-frame': (exposures.browse, ALL),
    'revisions-backup-frame': (exposures.revisions, TEAM),
    'get-backup-frame': (exposures.current, ALL),
    'scan-backup-frames': (exposures.evaluate, ALL),
    'register-white-card': (white_cards.register, TEAM),
    'revise-white-card': (white_cards.revise, TEAM),
    'withdraw-white-card': (white_cards.withdraw, ADMIN),
    'browse-white-card': (white_cards.browse, ALL),
    'revisions-white-card': (white_cards.revisions, TEAM),
    'get-white-card': (white_cards.current, ALL),
    'correct-luma': (white_cards.evaluate, ALL),
    'register-ranking-curve': (ranking_curves.register, TEAM),
    'revise-ranking-curve': (ranking_curves.revise, TEAM),
    'withdraw-ranking-curve': (ranking_curves.withdraw, ADMIN),
    'browse-ranking-curve': (ranking_curves.browse, ALL),
    'revisions-ranking-curve': (ranking_curves.revisions, TEAM),
    'get-ranking-curve': (ranking_curves.current, ALL),
    'rank-exposure-candidates': (ranking_curves.evaluate, ALL),
    'register-edit-bundle': (edit_bundles.register, TEAM),
    'revise-edit-bundle': (edit_bundles.revise, TEAM),
    'withdraw-edit-bundle': (edit_bundles.withdraw, ADMIN),
    'browse-edit-bundle': (edit_bundles.browse, ALL),
    'revisions-edit-bundle': (edit_bundles.revisions, TEAM),
    'get-edit-bundle': (edit_bundles.current, ALL),
    'resolve-edit-bundle': (edit_bundles.evaluate, ALL),
}

# Mutable evidence, revocations and revisions must be checked on every request.
NO_REPLAY = frozenset(OPERATIONS)
