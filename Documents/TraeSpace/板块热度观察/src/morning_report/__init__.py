"""每日早盘报告系统

Usage:
    from morning_report import MorningReport
    report = MorningReport()
    report.run()
"""

from .health_checker import HealthChecker
from .signal_analyzer import SignalAnalyzer
from .flow_predictor import FlowPredictor
from .cross_validator import CrossValidator
from .chart_generator import ChartGenerator
from .report_builder import ReportBuilder

__all__ = [
    'HealthChecker',
    'SignalAnalyzer',
    'FlowPredictor',
    'CrossValidator',
    'ChartGenerator',
    'ReportBuilder',
    'MorningReport',
]


class MorningReport:
    """早盘报告主控类"""

    def __init__(self, output_dir: str = None):
        import sys
        from pathlib import Path
        # 确保src在路径中
        project_root = Path(__file__).parent.parent.parent.absolute()
        src_path = project_root / 'src'
        if str(src_path) not in sys.path:
            sys.path.insert(0, str(src_path))

        from utils import load_config, setup_logger
        self.config = load_config()
        setup_logger(self.config)

        self.output_dir = Path(output_dir) if output_dir else project_root / 'output' / 'reports'
        self.output_dir.mkdir(parents=True, exist_ok=True)

        self.health = HealthChecker(self.config)
        self.signals = SignalAnalyzer(self.config)
        self.flow = FlowPredictor(self.config)
        self.cross = CrossValidator(self.config)
        self.charts = ChartGenerator(self.config)
        self.builder = ReportBuilder(self.config, self.output_dir)

    def run(self, target_date: str = None) -> str:
        """生成报告，返回报告文件路径"""
        from loguru import logger
        logger.info("开始生成早盘报告...")

        # Part A: 健康检查
        health_result = self.health.check(target_date)

        # A+: 数据严重异常时自动修复
        if health_result.get('overall_status') == 'critical':
            logger.warning("检测到数据严重异常(critical)，自动触发数据修复...")
            try:
                import sys
                from pathlib import Path
                project_root = Path(__file__).parent.parent.parent.absolute()
                scripts_path = str(project_root / 'scripts')
                if scripts_path not in sys.path:
                    sys.path.insert(0, scripts_path)
                from auto_repair import DataAutoRepair
                repairer = DataAutoRepair()
                repair_result = repairer.repair(target_date)
                if repair_result.get('all_green'):
                    logger.info("数据修复成功，重新执行健康检查...")
                    health_result = self.health.check(target_date)
                else:
                    logger.warning(f"数据修复后仍有异常 (修复{repair_result.get('fixed_count',0)}项, 失败{repair_result.get('failed_count',0)}项)，继续生成报告（报告将标注数据异常）")
            except Exception as e:
                logger.error(f"自动修复执行异常: {e}，继续生成报告")

        # Part B: 信号分析
        signal_result = self.signals.analyze(target_date)

        # B4: 资金流预测
        flow_result = self.flow.predict(target_date)

        # B5: 交叉验证
        cross_result = self.cross.validate(target_date)

        # 图表生成
        chart_paths = self.charts.generate(signal_result, flow_result, target_date)

        # 组装报告
        report_path = self.builder.build(
            health_result, signal_result, flow_result,
            cross_result, chart_paths, target_date
        )

        logger.info(f"报告生成完成: {report_path}")
        return report_path


if __name__ == '__main__':
    report = MorningReport()
    report.run()
