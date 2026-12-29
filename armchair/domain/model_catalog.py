"""Published robot sizes, checked against UR sources on 2026-10-09.

Reach is a manufacturer's envelope rating, not a DH link length. New Gen 7
marketing names stay reference-only until their own geometry is verified.
"""
from dataclasses import dataclass

BROCHURE = 'https://www.universal-robots.com/media/1801258/eng_199901_ur_main-product_brochure_web_1.pdf'


@dataclass(frozen=True)
class RobotSize:
    family: str
    reach_mm: int
    payload: str
    source: str
    note: str = ''


def datasheet(model):
    return f'https://www.universal-robots.com/manuals/latest/en/datasheets/{model.lower()}/'


ROBOT_SIZES = {
    'UR3': RobotSize('CB-Series', 500, '3 kg', BROCHURE),
    'UR5': RobotSize('CB-Series', 850, '5 kg', BROCHURE),
    'UR10': RobotSize('CB-Series', 1300, '10 kg', BROCHURE),
    'UR3e': RobotSize('e-Series', 500, '3 kg', datasheet('ur3e')),
    'UR5e': RobotSize('e-Series', 850, '5 kg', datasheet('ur5e')),
    'UR7e': RobotSize('e-Series', 850, '7.5 kg', datasheet('ur7e')),
    'UR10e': RobotSize('e-Series', 1300, '10 / 12.5 kg', datasheet('ur10e'),
                       'Payload depends on robot hardware revision; confirm your controller rating.'),
    'UR12e': RobotSize('e-Series', 1300, '12.5 kg', datasheet('ur12e')),
    'UR16e': RobotSize('e-Series', 900, '16 kg', datasheet('ur16e')),
    'UR8 Long': RobotSize('UR Series', 1750, '8 kg · 10 extended', datasheet('ur8long')),
    'UR15': RobotSize('UR Series', 1300, '15 kg · 17.5 extended', datasheet('ur15')),
    'UR18': RobotSize('UR Series', 950, '18 kg', datasheet('ur18')),
    'UR20': RobotSize('UR Series', 1750, '20 kg · 25 extended', datasheet('ur20')),
    'UR30': RobotSize('UR Series', 1300, '30 kg · 35 extended', datasheet('ur30')),
}
REFERENCE_ONLY = ('Listed in the current UR lineup. Model-specific kinematics and meshes are not in the verified '
                  'official description release; reference only.')
REACH_DIFFERS = (' The product-page reach differs from its linked legacy datasheet; the listing is shown here, without '
                 'changing the legacy geometry.')
ROBOT_SIZES.update({
    name: RobotSize('Gen 7', reach, payload, f'https://www.universal-robots.com/products/{name.lower()}/', note)
    for name, reach, payload, note in (
        ('UR3e-540', 540, '3 kg', REFERENCE_ONLY + REACH_DIFFERS),
        ('UR7e-920', 920, '7.5 kg', REFERENCE_ONLY + REACH_DIFFERS),
        ('UR12e-1300', 1300, '12.5 kg', REFERENCE_ONLY),
        ('UR10g-1750', 1750, '10 kg', REFERENCE_ONLY),
        ('UR17g-1300', 1300, '17.5 kg', REFERENCE_ONLY),
        ('UR18g-950', 950, '18 kg', REFERENCE_ONLY),
        ('UR20-1750', 1750, '20 kg · 25 extended', REFERENCE_ONLY),
        ('UR30-1300', 1300, '30 kg · 35 extended', REFERENCE_ONLY))})


def model_summary(model):
    spec = ROBOT_SIZES[model]
    return f'{spec.family}  ·  {spec.reach_mm:,} mm reach  ·  {spec.payload}'
