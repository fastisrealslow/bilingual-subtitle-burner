"""Choose a verified two-person composition before proposing a portrait crop."""
import json
import re


def eligible(report, picks, *, story, speaker, width, height, live, review, portrait,
             repair, duration):
    return bool(live and not review and not portrait and not repair and speaker == '林园'
                and width > height and len(picks) == 1
                and (story or picks[0].get('field_dialogue'))
                and report.get('passed') is True
                and isinstance(report.get('source_sha256'), str)
                and re.fullmatch('[0-9a-f]{64}', report['source_sha256'])
                and 20 <= duration <= 120)


def propose(preview, width, height, detector, roles, marks, evidence_path, *,
            source_sha256, start, duration, geometry_reason):
    """Require role evidence even when the preview has no cutaway at all.

    The one-frame-per-second preview is for routing only. The encoded film must repeat
    the role audit at full frame rate as well as the primary-face checks.
    """
    from wide_dialogue import plan
    record = dict(version=1, source_sha256=source_sha256, start=start, duration=duration,
                  width=width, height=height, geometry_reason=geometry_reason,
                  selected=False, final_quality_approved=False)
    try:
        record['stage'] = 'composition'
        def review_roles():
            record['stage'] = 'roles'
            return roles()
        proposal = plan(preview, width, height, detector, review_roles)
        review = proposal.get('role_review') or review_roles()
        if (review['scope'] != 'preview_1fps' or review['samples'] != proposal['samples']
                or abs(review['samples'] - duration) > .51
                or review['counts']['pair'] != proposal['pairs']
                or (not proposal.get('role_review') and review['counts']['insert'])):
            raise ValueError('对谈构图与角色复核记录不一致')
        record['stage'] = 'source_marks'
        marks()
        proposal.update(role_review=review, independent=True)
        record.update(stage='selected', selected=True, proposal=proposal)
        return proposal
    except ValueError as exc:
        record['reason'] = str(exc)
        return None
    except Exception as exc:
        record['reason'] = str(exc)[:300]
        record['error_type'] = type(exc).__name__
        raise
    finally:
        evidence_path.write_text(json.dumps(record, ensure_ascii=False, indent=2))


def lower_band_crop(proof_path, width, height, start, end):
    """One full-width alternative when a simultaneous top trim lost the faces.

    Reuse only the selected interval's raw measurements. The top is kept and
    must pass strict text/mark checks on a freshly decoded crop.
    """
    if not proof_path.is_file():
        return None
    proof = json.loads(proof_path.read_text())
    if (proof.get('passed') is not False or proof.get('source_start') != start
            or proof.get('source_end') != end or proof.get('source_resolution') != [width, height]
            or proof.get('reason') not in ('裁切后仍有持续原字幕或大标题', '裁切后仍有来源角标')):
        return None
    coverage = proof.get('raw_row_coverage', [])
    if len(coverage) != 100 or not all(0 <= v <= 1 for v in coverage):
        return None
    first = next((i for i in range(55, 97) if min(coverage[i:i+2]) >= .4), None)
    if first is None or first < 73:
        return None
    # Round removed pixels down, retaining at least 70% of the source.
    kept = height - int(height * (103 - first) / 100) // 2 * 2
    if width % 2 or kept % 2 or kept < 480 or width <= 2.1 * kept:
        return None
    return width, kept, 0, 0
