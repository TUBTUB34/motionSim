"""The physical checks no report can make from files, printed the same way in Program check and Robot Status PDFs."""
from armchair.adapters.pdf.document import INK, MUTED
from armchair.domain.checklist import DEPLOYMENT_CHECKS

PHYSICAL_CHECKS = {'mounting', 'environment', 'electrical', 'risk_assessment', 'safety_validation', 'inspection'}


def deployment_follow_up(document):
    """Keep physical checks separate from every computed finding and rating."""
    document.new_page('Physical installation follow-up')
    document.paragraph('Not assessed by this report. Source files and telemetry cannot verify these items. '
                       'Record the inspection evidence and outstanding actions in the deployment checklist.')
    document.y += 12
    document.rows('Manual checks · none assessed by this report',
                  [(check.title, [(check.guidance, INK, 'normal'),
                                  ('Source: ' + _short_sources(check), MUTED, 'normal')])
                   for check in DEPLOYMENT_CHECKS if check.key in PHYSICAL_CHECKS], label_width=125)
    document.paragraph('Guide: UR Installation Guide v1.3.3. Workshop: UR Application Deployment Workshop, May 2024. '
                       'Page numbers refer to the supplied PDFs. Apply the current model-specific manual; these '
                       'prompts are not a complete safety assessment.', size=8.5, color=MUTED)


def _short_sources(check):
    return ('; '.join(check.sources).replace('Installation Guide v1.3.3, PDF ', 'Guide ')
            .replace('Deployment Workshop 2024, PDF ', 'Workshop '))
