"""
FFC计算器单元测试
"""
import sys
import os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'src'))

import unittest
import numpy as np
import pandas as pd
from ffc_calculator import FFCCalculator


class TestFFCCalculator(unittest.TestCase):

    def setUp(self):
        self.config = {
            'ffc': {
                'fs_window': 5,
                'total_amount_fallback': 100.0,
                'weights': {'fi': 0.30, 'fs': 0.20, 'ff': 0.30, 'fd': 0.20},
                'thresholds': {
                    'fi_strong': 0.05, 'fs_stable': 0.50,
                    'ff_efficient': 10.0, 'fd_mainforce': 0.60
                }
            }
        }
        self.calc = FFCCalculator(self.config)

    def test_fi_calculation(self):
        """FI = net_inflow / total_amount"""
        df = pd.DataFrame({
            'net_inflow': [10.0, -5.0, 0.0],
            'total_amount': [100.0, 100.0, 100.0]
        })
        fi = self.calc.compute_fi(df)
        self.assertAlmostEqual(fi.iloc[0], 0.1, places=4)
        self.assertAlmostEqual(fi.iloc[1], -0.05, places=4)
        self.assertAlmostEqual(fi.iloc[2], 0.0, places=4)

    def test_fi_with_amount_column(self):
        """FI从amount列自动转换"""
        df = pd.DataFrame({
            'net_inflow': [10.0],
            'amount': [10000000000.0]  # 100亿元（元单位）
        })
        fi = self.calc.compute_fi(df)
        self.assertAlmostEqual(fi.iloc[0], 0.1, places=4)

    def test_fi_fallback(self):
        """total_amount缺失时使用fallback"""
        df = pd.DataFrame({'net_inflow': [10.0]})
        fi = self.calc.compute_fi(df)
        self.assertAlmostEqual(fi.iloc[0], 0.1, places=4)  # 10/100=0.1

    def test_fs_calculation(self):
        """FS = rolling CV of net_inflow"""
        # 构建7天历史数据，同一板块
        dates = pd.date_range('2024-01-01', periods=7).strftime('%Y%m%d')
        df = pd.DataFrame({
            'trade_date': dates,
            'ts_code': ['A'] * 7,
            'net_inflow': [10.0, 11.0, 10.5, 10.2, 10.8, 11.1, 10.3]
        })
        fs = self.calc.compute_fs(df, window=5)
        # 最后一天应该有FS值（CV较小，因为数据稳定）
        self.assertLess(fs.iloc[-1], 999)
        self.assertGreater(fs.iloc[-1], 0)

    def test_fs_insufficient_history(self):
        """历史不足时FS=999"""
        df = pd.DataFrame({
            'trade_date': ['20240101'],
            'ts_code': ['A'],
            'net_inflow': [10.0]
        })
        fs = self.calc.compute_fs(df)
        self.assertEqual(fs.iloc[0], 999)

    def test_ff_calculation(self):
        """FF = pct_chg / FI"""
        df = pd.DataFrame({
            'net_inflow': [10.0],
            'total_amount': [100.0],
            'pct_chg': [2.5]  # 百分比形式
        })
        ff = self.calc.compute_ff(df)
        # FI=0.1, pct_chg=2.5% -> 0.025/0.1 = 0.25
        self.assertAlmostEqual(ff.iloc[0], 0.25, places=2)

    def test_ff_zero_fi(self):
        """FI为0时FF返回0"""
        df = pd.DataFrame({
            'net_inflow': [0.0],
            'total_amount': [100.0],
            'pct_chg': [2.5]
        })
        ff = self.calc.compute_ff(df)
        self.assertEqual(ff.iloc[0], 0.0)

    def test_fd_calculation(self):
        """FD = main_net / abs(net_inflow)"""
        df = pd.DataFrame({
            'main_net': [8.0],
            'net_inflow': [10.0]
        })
        fd = self.calc.compute_fd(df)
        self.assertAlmostEqual(fd.iloc[0], 0.8, places=4)

    def test_fd_negative_net(self):
        """net_inflow为负时的FD"""
        df = pd.DataFrame({
            'main_net': [-8.0],
            'net_inflow': [-10.0]
        })
        fd = self.calc.compute_fd(df)
        self.assertAlmostEqual(fd.iloc[0], 0.8, places=4)

    def test_fd_zero_net(self):
        """net_inflow为0时FD返回0"""
        df = pd.DataFrame({
            'main_net': [0.0],
            'net_inflow': [0.0]
        })
        fd = self.calc.compute_fd(df)
        self.assertEqual(fd.iloc[0], 0.0)

    def test_compute_all_factors(self):
        """综合计算全部四因子"""
        df = pd.DataFrame({
            'trade_date': ['20240101', '20240102', '20240103',
                           '20240101', '20240102', '20240103'],
            'ts_code': ['A', 'A', 'A', 'B', 'B', 'B'],
            'sector_name': ['银行', '银行', '银行', '电子', '电子', '电子'],
            'net_inflow': [10.0, 11.0, 10.5, 5.0, 4.0, 5.5],
            'main_net': [8.0, 9.0, 8.5, 4.0, 3.0, 4.5],
            'total_amount': [100.0, 100.0, 100.0, 50.0, 50.0, 50.0],
            'pct_chg': [2.5, 3.0, 2.8, 1.5, 1.0, 1.8]
        })
        result = self.calc.compute_all_factors(df)
        self.assertIn('fi', result.columns)
        self.assertIn('fs', result.columns)
        self.assertIn('ff', result.columns)
        self.assertIn('fd', result.columns)
        self.assertIn('ffc_composite', result.columns)
        self.assertIn('ffc_rank', result.columns)

    def test_build_ffc_matrix(self):
        """测试矩阵构建"""
        df = pd.DataFrame({
            'ts_code': ['A'],
            'sector_name': ['银行'],
            'trade_date': ['20240101'],
            'fi': [0.1], 'fs': [0.3], 'ff': [0.25], 'fd': [0.8],
            'ffc_composite': [0.5], 'ffc_rank': [1.0]
        })
        matrix = self.calc.build_ffc_matrix(df, '20240101')
        self.assertEqual(len(matrix), 1)
        self.assertEqual(matrix.iloc[0]['sector_name'], '银行')

    def test_generate_signals(self):
        """测试信号生成"""
        df = pd.DataFrame({
            'fi': [0.06, 0.01, 0.08],
            'fs': [0.3, 0.8, 0.2],
            'ff': [15.0, 2.0, 20.0],
            'fd': [0.7, 0.3, 0.8],
            'ffc_composite': [0.9, 0.3, 0.95]
        })
        result = self.calc.generate_signals(df)
        self.assertIn('ffc_signal', result.columns)
        # 第一个满足所有强烈买入条件
        self.assertEqual(result.iloc[0]['ffc_signal'], '强烈买入')


if __name__ == '__main__':
    unittest.main()
