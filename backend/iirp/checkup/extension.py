"""How the application, the worker, the scheduler and migrations load the stock checkup.

Migrations are on their own branch with the revision prefix ``k``. Its tables hold shared
market data (company financials and computed checkups), which guests read too.
"""

from pathlib import Path

from iirp.checkup import fetch
from iirp.checkup.api import router
from iirp.config import ROOT
from iirp.extensions import JobSpec
from iirp.messages import msg

ROUTERS = (router,)
MIGRATIONS = Path(__file__).with_name("migrations")
MODELS = "iirp.checkup.models"
GUEST_PRIVATE_TABLES = ()
CATALOGS = (ROOT / "frontend/src/features/checkup/locales",)
# A lane of its own, never an SEC lane slot; provider "sec" keeps it waiting during SEC cooldowns.
JOBS = {fetch.KIND: JobSpec(lane=fetch.LANE, title=msg("checkup.title.financials"),
                            handler=fetch.run, provider="sec")}
# Reads companies' facts only while the machine is idle, on the idle-window lease.
IDLE_PARTICIPANTS = (fetch.participant(),)


def schedule(s):
    fetch.schedule(s)
