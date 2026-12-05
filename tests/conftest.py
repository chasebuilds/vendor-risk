from datetime import date

import pytest

from vendor_risk.config import load_config, load_questions
from vendor_risk.model import Response, Vendor

AS_OF = date(2026, 11, 30)


@pytest.fixture
def cfg():
    return load_config()


@pytest.fixture
def questions():
    return load_questions()


def resp(qid, answer, evidence_date=AS_OF, assessed=AS_OF, vendor="V1", cycle="2026", notes=""):
    return Response(vendor, cycle, assessed, qid, answer, "ref" if answer in ("yes", "partial") else "",
                    evidence_date, notes)


def vendor(vid="V1", data="regulated", access="production", crit="high", **kw):
    return Vendor(vendor_id=vid, name=kw.pop("name", f"Vendor {vid}"), service=kw.pop("service", "file sync"),
                  data_types=data, access_level=access, criticality=crit, owner=kw.pop("owner", "it@example.com"), **kw)
