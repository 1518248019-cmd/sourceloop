"""Regenerate the explicitly synthetic UI fixture; no API or network requests."""
import json
from pathlib import Path

quote = ('In this fictional observational study, participants who drank coffee had a lower recorded '
         'incidence of heart disease. The study does not establish causation and does not cover all populations.')
source = {'id': 'S1', 'url': 'https://example.org/fictional-classroom-study',
          'final_url': 'https://example.org/fictional-classroom-study',
          'title': 'Fictional classroom study — illustrative only', 'status': 'retrieved',
          'text': quote, 'truncated': False, 'error': '', 'retrieved_at': None}
claim = {'id': 'C1', 'text': 'Drinking coffee prevents heart disease for everyone.',
         'original_quote': 'Drinking coffee prevents heart disease for everyone.', 'source_ids': ['S1']}


def assessment(verdict, reason, chain, flag=False):
    return {'claim_id': 'C1', 'verdict': verdict, 'reason': reason,
            'evidence': [{'source_id': 'S1', 'quote': quote, 'quote_verified': False}],
            'evidence_chain': chain,
            'limitations': ['Synthetic study and invented outputs; no factual health conclusion can be drawn.'],
            'needs_review': flag, 'validation_warnings': []}


a = assessment('partially_supported', 'The excerpt reports an association but not prevention or universality.',
               ['Coffee drinkers had a lower recorded incidence.', 'An association does not show prevention for everyone.'], True)
b = assessment('insufficient_evidence', 'The fictional study establishes neither causation nor applicability to everyone.',
               ['The study explicitly disclaims causation.', 'It does not cover all populations.',
                'The universal prevention claim remains unestablished.'], True)
c = assessment('contradicted', 'The source explicitly warns that its observations cannot establish the claimed prevention.',
               ['The excerpt describes an observation.', 'Its stated limitations oppose the causal and universal wording.'], True)
revised_a = assessment('partially_supported', 'A related association is reported, but the full claim is not supported.',
                       ['Lower recorded incidence is an association.', 'Prevention and all-population scope are unsupported.'])
revised_c = assessment('insufficient_evidence', 'The full causal claim remains unproven; lack of proof is not proof of the opposite.',
                       ['The study cannot establish causation.', 'Its population scope is limited.'])


def score(reviewer, candidate, total_parts, reason):
    parts = dict(zip(('relevance', 'inference', 'scope', 'counterevidence'), total_parts))
    return {'claim_id': 'C1', 'candidate_id': 'P1' if (reviewer, candidate) in
            (('A', 'B'), ('B', 'C'), ('C', 'A')) else 'P2', 'reviewer': reviewer,
            'candidate': candidate, **parts, 'total': sum(total_parts), 'reason': reason}


scores = [
    score('A', 'B', (4, 4, 3, 3), 'B handles the missing causal evidence and population limit.'),
    score('A', 'C', (3, 2, 3, 2), 'C treats a lack of proof as a contradiction.'),
    score('B', 'C', (3, 2, 3, 3), 'C identifies the source limit but overstates contradiction.'),
    score('B', 'A', (3, 2, 3, 2), 'A preserves the related association but risks overstating support.'),
    score('C', 'A', (3, 2, 3, 2), 'A explains association, with a weaker final label.'),
    score('C', 'B', (4, 3, 3, 3), 'B gives the most cautious interpretation of limited evidence.'),
]
standing = {'claim_id': 'C1', 'winner': 'B', 'status': 'selected', 'candidates': [
    {'role': 'B', 'verdict': 'insufficient_evidence', 'score': 13.5, 'peer_totals': [14, 13]},
    {'role': 'C', 'verdict': 'insufficient_evidence', 'score': 10.5, 'peer_totals': [10, 11]},
    {'role': 'A', 'verdict': 'partially_supported', 'score': 10.0, 'peer_totals': [10, 10]},
]}
selected = {**b, 'selected_role': 'B',
            'selection_reason': "B's evidence chain led by 3.0 of 16 points; both peer reviews rated it at least adequate."}
result = {'schema_version': 2, 'run_id': 'illustrative-example', 'mode': 'synthetic_example',
          'created_at': None, 'input': claim['text'], 'claims': [claim], 'sources': [source],
          'initial_reviews': {'A': {'assessments': [a]}, 'B': {'assessments': [b]}, 'C': {'assessments': [c]}},
          'revisions': {'A': {'assessments': [revised_a]}, 'B': {'assessments': [b]},
                        'C': {'assessments': [revised_c]}},
          'disputed_claim_ids': ['C1'], 'peer_scores': scores, 'standings': [standing],
          'final': {'assessments': [selected], 'summary':
                    'Illustrative peer review selected an evidence chain for one fictional claim.'},
          'warnings': ['All study content, model responses and scores are invented for interface demonstration.',
                       'No websites or models were contacted.'],
          'calls': [], 'roles': [{'role': role, 'model': 'Illustrative model ' + role, 'configured': False}
                               for role in 'ABC'], 'elapsed_seconds': 0}
Path(__file__).with_name('offline_result.json').write_text(json.dumps(result, indent=2), encoding='utf-8')
