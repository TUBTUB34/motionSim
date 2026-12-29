"""What every program check produces: findings, their categories and the UR references they cite."""
from dataclasses import dataclass
from enum import IntEnum

REFERENCES = (
    ('UR Important Deployment Points (CB-Series/e-Series)', 'https://www.universal-robots.com/articles/ur/robot-care-maintenance/important-deployment-points/'),
    ('UR PolyScope 5.24 Script Manual: MoveJ', 'https://www.universal-robots.com/manuals/EN/HTML/SW5_24/Content/prod-scriptmanual/all_scripts/movej_qa14v105t0r.htm'),
    ('UR Motion Version (PolyScope 5.22+)', 'https://www.universal-robots.com/manuals/EN/HTML/SW5_22/Content/prod-scriptmanual/all_scripts/motion_version_desc.htm'),
    ('UR Blend Parameters', 'https://www.universal-robots.com/manuals/EN/HTML/SW5_19/Content/prod-usr-man/software/PolyScope/content/BasicProgNodes/commandtab_way_blend_para.htm'),
    ('UR Payload configuration (PolyScope 5.24)', 'https://www.universal-robots.com/manuals/EN/HTML/SW5_24/Content/prod-scriptmanual/all_scripts/set_target_payload.htm'),
    ('UR OptiMove parameter ranges', 'https://www.universal-robots.com/manuals/EN/HTML/SW5_24/Content/prod-scriptmanual/all_scripts/movej_optimove.htm'),
    ('UR MoveC geometry and units', 'https://www.universal-robots.com/manuals/EN/HTML/SW5_24/Content/prod-scriptmanual/all_scripts/movec_pose_via_pose_toa1.htm'),
    ('UR SpeedL velocity and acceleration', 'https://www.universal-robots.com/manuals/EN/HTML/SW5_24/Content/prod-scriptmanual/all_scripts/speedl_xd_a_t_aRot_a.htm'),
    ('UR ServoJ parameters', 'https://www.universal-robots.com/manuals/EN/HTML/SW5_24/Content/prod-scriptmanual/all_scripts/servoj_qavt0-008lookahead_time.htm'),
    ('UR configurable joint and tool speed limits', 'https://www.universal-robots.com/manuals/EN/HTML/SW5_25/Content/prod-usr-man/complianceUR7e/H_g5_sections/safetyFunctionsAndinterfaces/configurable_functions.htm'),
    ('UR Application Deployment Workshop (May 2024), PDF pp. 25, 29–30: payload transitions and inertia', 'https://s3-eu-west-1.amazonaws.com/ur-support-site/100103/UR%20Application%20Deployment_Workshop_2024.pdf'),
    ('UR Application Deployment Workshop (May 2024), PDF pp. 33–36: blends and process motion', 'https://s3-eu-west-1.amazonaws.com/ur-support-site/100103/UR%20Application%20Deployment_Workshop_2024.pdf'),
    ('UR Installation Guide v1.3.3, PDF pp. 7, 10–11 (printed pp. 6, 9–10): continuity, processing and interfaces', 'https://s3-eu-west-1.amazonaws.com/ur-support-site/100103/Installation%20Guide%20V1.3.3_ENGLISH.pdf'),
    ('UR Application Deployment Workshop (May 2024), PDF pp. 58–61: diagnostic instrumentation', 'https://s3-eu-west-1.amazonaws.com/ur-support-site/100103/UR%20Application%20Deployment_Workshop_2024.pdf'),
)


class Ref(IntEnum):
    """Positions in REFERENCES."""
    DEPLOYMENT = 0
    MOVEJ = 1
    MOTION_VERSION = 2
    BLENDS = 3
    TARGET_PAYLOAD = 4
    OPTIMOVE = 5
    MOVEC = 6
    SPEEDL = 7
    SERVOJ = 8
    SPEED_LIMITS = 9
    WORKSHOP_PAYLOAD = 10
    WORKSHOP_BLENDS = 11
    INSTALLATION_GUIDE = 12
    WORKSHOP_DIAGNOSTICS = 13


CATEGORIES = ('Initial payload / CoG / inertia', 'Dynamic payload changes', 'Initial TCP',
              'Dynamic TCP changes', 'Acceleration recommendations', 'Blend radius overlap',
              'Blended motion continuation', 'Velocity specifications', 'Move distances',
              'Payload transition and inertia', 'Process motion and waits',
              'Diagnostics and program efficiency')
(PAYLOAD, PAYLOAD_CHANGES, TCP, TCP_CHANGES, ACCELERATION, BLEND_OVERLAP, CONTINUATION, VELOCITY, DISTANCE,
 TRANSITION, PROCESS, DIAGNOSTICS) = CATEGORIES

# Results, from what the source proves wrong to what it proves right.
REVIEW = 'Review recommended'
MANUAL = 'Manual review'
OBSERVED = 'Source observation'
WITHIN = 'Within guideline'
STATUSES = (WITHIN, OBSERVED, MANUAL, REVIEW)


@dataclass(frozen=True)
class Finding:
    category: str
    status: str
    detail: str
    line: int = 0
    evidence: str = ''
    reference: int = Ref.DEPLOYMENT


def finding(category, status, detail, call=None, reference=Ref.DEPLOYMENT):
    """A Finding located at ``call``, or about the whole program without one."""
    return Finding(category, status, detail, call.line if call else 0, call.excerpt if call else '', reference)
