"""arXiv taxonomy: category -> archive -> group (T03).

Each paper's categories (e.g. ``cs.CL``, ``hep-th``, legacy ``cmp-lg``) are
denormalized at ingest time into two keyword fields (DESIGN.md §3.2):

  - ``archives`` : the archive prefix of a category (``cs.CL`` -> ``cs``,
                   ``hep-th`` -> ``hep-th``)
  - ``groups``   : the top-level arXiv group of that archive (``cs`` -> ``cs``,
                   ``hep-th`` -> ``physics``)

This module is the single source of that mapping, including the **legacy**
archives that arXiv retired and folded into modern categories (``cmp-lg`` ->
Computation and Language -> ``cs``). Ingestion (T07) and faceting (T09) both
import it. Standard library only.
"""

from __future__ import annotations

# The eight top-level arXiv groups (DESIGN.md §3.2) + display names.
GROUP_NAMES: dict[str, str] = {
    "cs": "Computer Science",
    "math": "Mathematics",
    "physics": "Physics",
    "stat": "Statistics",
    "q-bio": "Quantitative Biology",
    "q-fin": "Quantitative Finance",
    "eess": "Electrical Engineering and Systems Science",
    "econ": "Economics",
}

# Modern archives -> group. Most groups have a single same-named archive; the
# Physics group spans many archives.
_MODERN: dict[str, str] = {
    # single-archive groups
    "cs": "cs",
    "math": "math",
    "stat": "stat",
    "q-bio": "q-bio",
    "q-fin": "q-fin",
    "eess": "eess",
    "econ": "econ",
    # Physics group
    "astro-ph": "physics",
    "cond-mat": "physics",
    "gr-qc": "physics",
    "hep-ex": "physics",
    "hep-lat": "physics",
    "hep-ph": "physics",
    "hep-th": "physics",
    "math-ph": "physics",  # Mathematical Physics is listed under the Physics group
    "nlin": "physics",
    "nucl-ex": "physics",
    "nucl-th": "physics",
    "physics": "physics",
    "quant-ph": "physics",
}

# Legacy archives arXiv retired and mapped into modern categories. Kept so old
# IDs (e.g. ``cmp-lg/9404002``) still land in the right group.
_LEGACY: dict[str, str] = {
    "cmp-lg": "cs",      # Computation and Language -> cs.CL
    "alg-geom": "math",  # Algebraic Geometry -> math.AG
    "dg-ga": "math",     # Differential Geometry -> math.DG
    "q-alg": "math",     # Quantum Algebra -> math.QA
    "funct-an": "math",  # Functional Analysis -> math.FA
    "chao-dyn": "physics",   # Chaotic Dynamics -> nlin.CD
    "solv-int": "physics",   # Solitons & Integrable Systems -> nlin.SI
    "patt-sol": "physics",   # Pattern Formation -> nlin.PS
    "adap-org": "physics",   # Adaptation & Self-Organizing Systems -> nlin.AO
    "comp-gas": "physics",   # Cellular Automata & Lattice Gases -> nlin.CG
    "mtrl-th": "physics",    # Materials Theory -> cond-mat
    "supr-con": "physics",   # Superconductivity -> cond-mat.supr-con
    "acc-phys": "physics",   # Accelerator Physics -> physics.acc-ph
    "ao-sci": "physics",     # Atmospheric-Oceanic Sciences -> physics.ao-ph
    "atom-ph": "physics",    # Atomic Physics -> physics.atom-ph
    "bayes-an": "physics",   # Bayesian Analysis -> physics.data-an
    "plasm-ph": "physics",   # Plasma Physics -> physics.plasm-ph
    "chem-ph": "physics",    # Chemical Physics -> physics.chem-ph
}

# archive code -> group (modern + legacy)
ARCHIVE_TO_GROUP: dict[str, str] = {**_MODERN, **_LEGACY}

LEGACY_ARCHIVES: frozenset[str] = frozenset(_LEGACY)


def primary_archive(category: str) -> str:
    """Return the archive prefix of an arXiv category.

    ``cs.CL`` -> ``cs``; ``astro-ph.CO`` -> ``astro-ph``; ``hep-th`` -> ``hep-th``;
    legacy ``cmp-lg`` -> ``cmp-lg``. Split on the first dot only; hyphenated
    archive codes have no dot.
    """
    return category.split(".", 1)[0]


def group_for_category(category: str) -> str | None:
    """Return the top-level group for a category, or ``None`` if unknown."""
    return ARCHIVE_TO_GROUP.get(primary_archive(category))


def archives_for_categories(categories: list[str]) -> list[str]:
    """Unique archive codes for a paper's categories, order-preserving."""
    out: list[str] = []
    for cat in categories:
        arch = primary_archive(cat)
        if arch not in out:
            out.append(arch)
    return out


def groups_for_categories(categories: list[str]) -> list[str]:
    """Unique groups for a paper's categories, order-preserving.

    Unknown archives are skipped (ingestion should log them; an empty result
    means every category was unrecognised).
    """
    out: list[str] = []
    for cat in categories:
        grp = ARCHIVE_TO_GROUP.get(primary_archive(cat))
        if grp is not None and grp not in out:
            out.append(grp)
    return out


if __name__ == "__main__":  # quick manual check
    for c in ["cs.CL", "hep-th", "astro-ph.CO", "cmp-lg", "math.AG"]:
        print(f"{c:18} archive={primary_archive(c):10} group={group_for_category(c)}")
