"""UAT 破坏性版本：故意抛错。"""
import pandas as pd


class Strategy:
    def generate(self, ctx) -> pd.DataFrame:
        raise RuntimeError("boom")
