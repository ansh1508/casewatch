from .ecourts import ECourts
from .ecourts_hc import ECourtsHC


def for_cnr(cnr, **kwargs):
    # shortcut: High Court CNRs carry "HC" at chars 3-4 (e.g. UKHC01...); confirm no district code is "HC".
    return (ECourtsHC if cnr[2:4] == "HC" else ECourts)(**kwargs)
