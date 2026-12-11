import copy
import datetime as dt
import importlib.util
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('routing_policy', ROOT / 'model-switcher/scripts/routing_policy.py')
policy = importlib.util.module_from_spec(spec); spec.loader.exec_module(policy)
NOW = dt.datetime(2026, 10, 29, tzinfo=dt.timezone.utc)


def request(kind='routine', difficulty='bounded', **task_changes):
    task = {'kind': kind, 'difficulty': difficulty, 'risk': 'low',
            'objective': 'Repair the bounded output', 'next_action': 'Edit only the selected file',
            'verification': 'Run the frozen acceptance command and inspect exact output',
            'permitted_files': ['selected.py'], 'permitted_actions': ['edit', 'test']}
    task.update(task_changes)
    return {'task': task, 'current_selection': {'model': policy.SOL, 'effort': 'xhigh',
                            'observed_at': NOW.isoformat()},
            'catalog': {'observed_at': NOW.isoformat(), 'data': [
                {'model': m, 'efforts': list(policy.EFFORTS if m != policy.LUNA else policy.EFFORTS[:-1])}
                for m in (policy.SOL, policy.ASTRA, policy.TERRA, policy.LUNA)]}}


def native_catalog_request(*args, **kwargs):
    value = request(*args, **kwargs)
    efforts = ['low', 'medium', 'high', 'xhigh', 'max', 'ultra']
    value['catalog']['data'] = [
        {'model': model, 'supportedReasoningEfforts': [
            {'reasoningEffort': effort} for effort in model_efforts
        ]}
        for model, model_efforts in [
            ('gpt-6-astra', efforts), ('gpt-6.1-sol', efforts),
            ('gpt-6.2-astra', efforts), ('gpt-6.2-sol', efforts),
            ('gpt-6.3-astra', efforts + ['persistent']),
        ]
    ]
    return value


class RoutingPolicy(unittest.TestCase):
    def run_policy(self, value):
        return policy.recommend(value, NOW)

    def test_easy_and_bounded_routine_use_economical_models(self):
        self.assertEqual(self.run_policy(request(difficulty='simple'))['assignment']['model'], policy.LUNA)
        self.assertEqual(self.run_policy(request())['assignment']['effort'], 'medium')

    def test_bounded_code_uses_sol_medium(self):
        result = self.run_policy(request('coding'))
        self.assertEqual((result['assignment']['model'], result['assignment']['effort']), (policy.SOL, 'medium'))
        self.assertTrue(result['transition_required'])
        self.assertTrue(result['checkpoint_required'])

    def test_bounded_visual_work_uses_terra(self):
        self.assertEqual(self.run_policy(request('visual'))['assignment']['model'], policy.TERRA)

    def test_hard_and_high_risk_work_use_stronger_assignment(self):
        for value in [request('analysis', 'hard'), request('coding', risk='high'), request('coding', failed_checks=1)]:
            result = self.run_policy(value)
            self.assertEqual((result['assignment']['model'], result['assignment']['effort']), (policy.ASTRA, 'xhigh'))
            self.assertEqual(result['review_assignment']['model'], policy.ASTRA)

    def test_hardest_serial_does_not_delegate(self):
        result = self.run_policy(request('analysis', 'hardest', delegation_allowed=False, independent_parts=3))
        self.assertEqual(result['assignment']['effort'], 'max')

    def test_native_catalog_uses_newer_models_at_the_policy_effort(self):
        code = self.run_policy(native_catalog_request('coding'))
        self.assertEqual((code['assignment']['model'], code['assignment']['effort']),
                         ('gpt-6.2-sol', 'medium'))
        self.assertEqual(code['review_assignment'], {'model': 'gpt-6.2-sol', 'effort': 'high'})
        serial = self.run_policy(native_catalog_request('analysis', 'hardest'))
        self.assertEqual((serial['assignment']['model'], serial['assignment']['effort']),
                         ('gpt-6.3-astra', 'max'))
        self.assertEqual(serial['review_assignment'], {'model': 'gpt-6.3-astra', 'effort': 'xhigh'})

    def test_matching_native_ultra_selection_needs_no_switch(self):
        value = native_catalog_request('analysis', 'hardest', independent_parts=3, delegation_allowed=True)
        value['current_selection'] = {'model': 'gpt-6.3-astra', 'effort': 'ultra',
                                      'observed_at': NOW.isoformat()}
        result = self.run_policy(value)
        self.assertEqual((result['assignment']['model'], result['assignment']['effort']),
                         ('gpt-6.3-astra', 'ultra'))
        self.assertFalse(result['transition_required'])
        self.assertFalse(result['checkpoint_required'])
        self.assertEqual(result['transition_guidance']['status'], 'already_selected')
        self.assertEqual(result['review_assignment'], {'model': 'gpt-6.3-astra', 'effort': 'xhigh'})

    def test_model_fallbacks_preserve_the_requested_policy_effort(self):
        value = native_catalog_request('analysis', 'hard')
        models = value['catalog']['data']
        models[-1]['supportedReasoningEfforts'] = [{'reasoningEffort': 'max'}, {'reasoningEffort': 'persistent'}]
        for model in ('gpt-6.2-astra', 'gpt-6-astra'):
            with self.subTest(model=model):
                result = self.run_policy(value)
                self.assertEqual((result['assignment']['model'], result['assignment']['effort']), (model, 'xhigh'))
                models[:] = [entry for entry in models if entry['model'] != model]

        value = native_catalog_request('coding')
        value['catalog']['data'] = [entry for entry in value['catalog']['data'] if entry['model'] != 'gpt-6.2-sol']
        result = self.run_policy(value)
        self.assertEqual((result['assignment']['model'], result['assignment']['effort']), ('gpt-6.1-sol', 'medium'))

    def test_persistent_is_a_catalog_effort_with_an_explicit_picker_route(self):
        value = native_catalog_request('analysis', 'hardest')
        value['catalog']['data'] = [{'model': 'gpt-6.3-astra', 'efforts': ['persistent']}]
        result = self.run_policy(value)
        self.assertIsNone(result['assignment'])
        self.assertEqual(result['transition_guidance']['status'], 'no_supported_target')

        target = {'model': 'gpt-6.3-astra', 'effort': 'persistent'}
        value['explicit_selection'] = target
        result = self.run_policy(value)
        self.assertEqual(result['action'], 'manual_handoff')
        self.assertEqual(result['handoff']['requested_assignment'], target)
        self.assertFalse(result['transition_required'])
        self.assertEqual(result['transition_guidance']['status'], 'explicit_selection_requires_picker')

        value['current_selection'] = dict(target, observed_at=NOW.isoformat())
        result = self.run_policy(value)
        self.assertFalse(result['transition_required'])
        self.assertFalse(result['checkpoint_required'])
        self.assertEqual(result['transition_guidance']['status'], 'already_selected')

    def test_malformed_catalog_efforts_are_still_rejected(self):
        value = native_catalog_request()
        for fields in (
            {'efforts': ['future-effort']}, {'efforts': 'medium'}, {'efforts': [None]},
            {'supportedReasoningEfforts': 'medium'}, {'supportedReasoningEfforts': ['medium']},
            {'supportedReasoningEfforts': [{}]}, {'supportedReasoningEfforts': []},
        ):
            with self.subTest(fields=fields):
                value['catalog']['data'][-1] = dict(fields, model='gpt-6.3-astra')
                with self.assertRaisesRegex(ValueError, r'[Cc]atalog effort'):
                    self.run_policy(value)

    def test_ultra_needs_both_permission_and_separable_work(self):
        self.assertEqual(self.run_policy(request('analysis', 'hardest', delegation_allowed=True, independent_parts=3))['assignment']['effort'], 'ultra')
        self.assertNotEqual(self.run_policy(request('analysis', 'hardest', delegation_allowed=True, independent_parts=1))['assignment']['effort'], 'ultra')
        value = request(); value['explicit_selection'] = {'model': policy.ASTRA, 'effort': 'ultra'}
        result = self.run_policy(value)
        self.assertEqual(result['action'], 'manual_handoff')
        self.assertEqual(result['transition_guidance']['status'], 'explicit_ultra_not_qualified')
        self.assertIsNone(result['assignment'])
        self.assertFalse(result['execution_authorized'])

    def test_explicit_choice_and_effort_only_choice_are_preserved(self):
        value = request('analysis', 'hardest')
        value['explicit_selection'] = {'model': policy.SOL, 'effort': 'medium'}
        self.assertEqual(self.run_policy(value)['assignment']['effort'], 'medium')
        value['explicit_selection'] = {'effort': 'high'}
        self.assertEqual(self.run_policy(value)['assignment']['model'], policy.SOL)

    def test_explicit_older_model_is_kept_with_newer_catalog_options(self):
        value = native_catalog_request('analysis', 'hard')
        value['explicit_selection'] = {'model': 'gpt-6-astra', 'effort': 'high'}
        result = self.run_policy(value)
        self.assertEqual((result['assignment']['model'], result['assignment']['effort']),
                         ('gpt-6-astra', 'high'))

    def test_explicit_unsupported_choice_does_not_silently_fallback(self):
        value = request(); value['explicit_selection'] = {'model': policy.LUNA, 'effort': 'ultra'}
        result = self.run_policy(value)
        self.assertEqual(result['action'], 'manual_handoff')
        self.assertEqual(result['preferred'], value['explicit_selection'])
        self.assertEqual(result['transition_guidance']['status'], 'explicit_selection_unavailable')
        self.assertEqual(result['transition_guidance']['selection_status'], 'not_selected')
        self.assertIsNone(result['assignment'])
        self.assertFalse(result['execution_authorized'])

    def test_opt_out_and_actual_stop_are_independent(self):
        value = request(); value['routing_opt_out'] = True
        self.assertEqual(self.run_policy(value)['assignment'], value['current_selection'])
        for key in ('stopped', 'provider_denied', 'at_limit'):
            stopped = copy.deepcopy(value); stopped[key] = True
            self.assertEqual(self.run_policy(stopped)['action'], 'handoff')

    def test_catalog_absence_never_forces_a_weaker_hard_assignment(self):
        value = request('analysis', 'hard')
        value['catalog']['data'] = [value['catalog']['data'][-1]]
        result = self.run_policy(value)
        self.assertEqual(result['action'], 'manual_handoff')
        self.assertEqual(result['handoff']['verification'], value['task']['verification'])

    def test_live_catalog_limits_efforts_and_specialist_fallback(self):
        value = request('visual'); value['catalog']['data'] = [value['catalog']['data'][0]]
        self.assertEqual(self.run_policy(value)['assignment']['model'], policy.SOL)
        value['catalog']['data'][0]['efforts'] = ['low']
        self.assertEqual(self.run_policy(value)['action'], 'manual_handoff')

    def test_stale_future_and_ambiguous_catalogs_rejected(self):
        for stamp in ('2000-01-01T00:00:00+00:00', '2100-01-01T00:00:00+00:00'):
            value = request(); value['catalog']['observed_at'] = stamp
            with self.assertRaises(ValueError): self.run_policy(value)
        value = request(); value['catalog']['data'].append(value['catalog']['data'][0])
        with self.assertRaisesRegex(ValueError, 'Ambiguous'): self.run_policy(value)

    def test_noop_and_trivial_overhead_do_not_create_a_transition(self):
        value = request('coding'); value['current_selection']['effort'] = 'medium'
        self.assertFalse(self.run_policy(value)['transition_required'])
        value = request(difficulty='simple', trivial=True)
        self.assertEqual(self.run_policy(value)['action'], 'keep_current')
        self.assertFalse(self.run_policy(value)['checkpoint_required'])

    def test_current_selection_requires_a_fresh_readback(self):
        for selection, expected in [
            ({'model': policy.SOL, 'effort': 'medium'}, 'current_selection_unknown'),
            ({'model': policy.SOL, 'effort': 'medium', 'observed_at': '2026-10-28T23:57:59+00:00'},
             'current_selection_stale'),
            ({'model': policy.SOL, 'effort': 'medium', 'observed_at': '2026-10-29T00:00:01+00:00'},
             'current_selection_stale'),
            ({'model': policy.SOL, 'effort': 'medium', 'observed_at': 'not-a-timestamp'},
             'current_selection_stale'),
        ]:
            with self.subTest(selection=selection):
                value = request('coding')
                value['current_selection'] = selection
                result = self.run_policy(value)
                self.assertIsNone(result['transition_required'])
                self.assertIsNone(result['checkpoint_required'])
                self.assertEqual(result['transition_guidance']['status'], expected)
                self.assertEqual(result['transition_guidance']['selection_status'], 'not_selected')
                self.assertFalse(result['execution_authorized'])

        value = request('coding')
        value['current_selection'] = {'model': policy.SOL, 'effort': 'medium',
                                      'observed_at': '2026-10-29T00:00:00+00:00'}
        result = self.run_policy(value)
        self.assertFalse(result['transition_required'])
        self.assertFalse(result['checkpoint_required'])
        self.assertEqual(result['transition_guidance']['status'], 'already_selected')

    def test_handoff_preserves_exact_scope_action_and_acceptance(self):
        value = request('coding'); result = self.run_policy(value)
        for key in ('objective', 'next_action', 'verification', 'permitted_files', 'permitted_actions'):
            self.assertEqual(result['handoff'][key], value['task'][key])
        self.assertEqual(result['handoff']['model'], result['assignment']['model'])
        self.assertEqual(result['handoff']['effort'], result['assignment']['effort'])
        self.assertFalse(result['execution_authorized'])

    def test_missing_bounded_contract_and_boolean_counts_rejected(self):
        for key in ('objective', 'next_action', 'verification', 'permitted_files', 'permitted_actions'):
            value = request(); del value['task'][key]
            with self.assertRaises(ValueError): self.run_policy(value)
        for key in ('failed_checks', 'independent_parts'):
            value = request(); value['task'][key] = True
            with self.assertRaises(ValueError): self.run_policy(value)


if __name__ == '__main__':
    unittest.main()
