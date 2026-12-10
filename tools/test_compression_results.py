"""Checks for postprocessing errors that could change engineering conclusions."""
from copy import deepcopy
from pathlib import Path
import unittest
import tempfile
from unittest.mock import patch

from tools import batch_tasks
from tools import compression_workbench as solver
from tools.compression_results import assess, pair_series, read_results, report_html, _ascii


class PairingTests(unittest.TestCase):
    def test_interpolates_only_in_shared_time_interval(self):
        pairs = pair_series([(0, 0), (2, -.02)], [(-1, 10), (0, 0), (1, 8), (2, 9), (3, 30)])
        self.assertEqual(pairs, [[0, 0, 0], [1, .01, 8], [2, .02, 9]])

    def test_binout_roundoff_preserves_final_sample(self):
        pairs = pair_series([(0, 0), (.01, -.01)], [(0, 0), (.01000000006, 10)])
        self.assertEqual(len(pairs), 2)
        self.assertAlmostEqual(pairs[-1][1], .01)

    def test_rejects_nonfinite_raw_output(self):
        with self.assertRaises(ValueError):
            pair_series([(0, 0), (1, float('nan'))], [(0, 0), (1, 1)])


class AsciiResultTests(unittest.TestCase):
    def test_synthetic_solver_output_and_similarly_named_fields(self):
        with tempfile.TemporaryDirectory() as folder:
            run=Path(folder)
            (run/'nodout').write_text(' nodal output at time 1.0E-3\n 13 1.0E-3 2.0E-3 -3.0E-3 0 0 0\n')
            (run/'rcforc').write_text(' slave 1 time 1.0E-3 x 3.0E0 y 4.0E0 z 0.0E0\n')
            (run/'glstat').write_text(' time ................ 1.0E-3\n time step size ...... 1.0E-6\n kinetic energy ...... 2.0E0\n internal energy ..... 4.0E0\n total energy ........ 6.0E0\n total energy / initial energy . 1.0E0\n')
            disp,force,energy,sources,_=_ascii(run,{'node':13,'axis':'z','contact':1})
            self.assertEqual(disp,[(.001,-.003)]); self.assertEqual(force,[(.001,5.0)])
            self.assertEqual(energy['time'],[.001]); self.assertEqual(energy['total'],[6.0])
            self.assertEqual(sources['energy'],'glstat')


class QualityTests(unittest.TestCase):
    def data(self, ke, ie):
        return {'force_displacement': [[0, 0, 0], [.01, .01, 1]],
                'energy': {'time': [0, .01], 'kinetic': [0, ke], 'internal': [0, ie]}}

    def test_high_kinetic_energy_requires_review(self):
        metrics, quality = assess(self.data(8, .00016))
        self.assertAlmostEqual(metrics['final_kinetic_internal_ratio'], 50000)
        self.assertEqual(quality['status'], 'review_required')
        self.assertIn('dynamic_energy', [c['code'] for c in quality['checks']])

    def test_low_kinetic_energy_does_not_claim_validation(self):
        _, quality = assess(self.data(.001, 1))
        self.assertEqual(quality['status'], 'not_validated')

    def test_displacement_warning_uses_actual_target(self):
        data=self.data(.001,1)
        data['settings']={'target':.05,'node':46,'quasistatic':True}
        _,quality=assess(data)
        warning=next(c for c in quality['checks'] if c['code']=='displacement')
        self.assertIn('0.05 mm',warning['message'])
        self.assertNotIn('0.01 mm',warning['message'])

    def test_zero_internal_energy_is_not_passed(self):
        _, quality = assess(self.data(0, 0))
        self.assertEqual(quality['status'], 'review_required')


class ResourceTests(unittest.TestCase):
    def test_small_mesh_rejects_excess_mpi_ranks_before_writing_task(self):
        with patch.object(solver, 'solver_path', return_value=Path('solver.exe')):
            with self.assertRaisesRegex(ValueError, '2'):
                batch_tasks.plan({'base': deepcopy(solver.DEFAULT), 'youngValues': [70000],
                                  'ncpu': 8, 'profile': 'msmpi'})

    def test_error_20019_gets_useful_classification(self):
        with patch.object(batch_tasks, 'log_tail', return_value='*** Error 20019 (STR+19)\nError termination'):
            state, message = batch_tasks.classify(Path('.'), 1)
        self.assertEqual(state, '失败')
        self.assertIn('单元', message)


if __name__ == '__main__':
    unittest.main()
