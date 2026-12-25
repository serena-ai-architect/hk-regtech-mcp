"""Two-step materiality test for an agent deployment.

Step 1 (reach): can the deployment significantly affect positions, obligations
or operations?  Step 2 (oversight): does genuine per-action human approval stand
between the deployment and the harm, and is the staged action reversible?

The test is binary. A deployment is either material or it is not; there are no
tiers. The function is deterministic so the same inputs always give the same
answer and the reasoning can be stored with the record.
"""

from __future__ import annotations

from trust_broker.models import MaterialityAssessment, OversightAssessment, ReachAssessment


def assess_materiality(
    reach: ReachAssessment,
    oversight: OversightAssessment,
) -> tuple[bool, str]:
    """Apply the two-step test.

    Returns:
        (is_material, rationale). The rationale names the step that decided it.
    """
    categories = [
        name
        for name, hit in (
            ("positions", reach.positions),
            ("obligations", reach.obligations),
            ("operations", reach.operations),
        )
        if hit
    ]
    if reach.inherits_reach_from:
        categories.append("inherited from " + ", ".join(reach.inherits_reach_from))

    has_reach = bool(categories) and reach.significant

    if not has_reach:
        if reach.material_external_sharing_of_sensitive_data:
            return True, (
                "Step 1: no significant reach, but the deployment shares sensitive data "
                "externally to a material degree. Treated as material."
            )
        if categories:
            return False, (
                f"Step 1: reach over {', '.join(categories)} exists but is not significant "
                "against the institution's thresholds. Not material."
            )
        return False, (
            "Step 1: no reach over positions, obligations or operations, and no material "
            "external sharing of sensitive data. Not material."
        )

    reach_text = ", ".join(categories)
    if not oversight.approval_is_genuine:
        missing = [
            label
            for label, ok in (
                ("per-action approval", oversight.per_action_approval),
                ("approver sees the substance", oversight.approver_sees_substance),
                ("approver can reject", oversight.approver_can_reject),
                ("a rejection is accepted", oversight.rejection_is_accepted),
                ("action stays pending until decided", oversight.actions_pending_until_decided),
            )
            if not ok
        ]
        return True, (
            f"Step 1: significant reach over {reach_text}. Step 2: no genuine per-action "
            f"human approval (missing: {', '.join(missing)}). Material."
        )

    if oversight.staged_action_irreversible:
        return True, (
            f"Step 1: significant reach over {reach_text}. Step 2: approval is genuine "
            "but the staged action is irreversible. Material."
        )

    return False, (
        f"Step 1: significant reach over {reach_text}. Step 2: genuine per-action approval "
        "stands before a reversible action. Not material."
    )


def build_assessment(
    reach: ReachAssessment,
    oversight: OversightAssessment,
    **fields: object,
) -> MaterialityAssessment:
    """Run the test and return a filled-in assessment."""
    is_material, rationale = assess_materiality(reach, oversight)
    return MaterialityAssessment(
        reach=reach,
        oversight=oversight,
        is_material=is_material,
        rationale=rationale,
        **fields,  # type: ignore[arg-type]
    )
