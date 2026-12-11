import ast
import os
import unittest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

ANTI_THROTTLE = [
    "--disable-backgrounding-occluded-windows",
    "--disable-renderer-backgrounding",
    "--disable-background-timer-throttling",
]


def launch_args_expr():
    """找出 launch_persistent_context 用的 kwargs 里 args= 的表达式。"""
    with open(os.path.join(HERE, "s7p_review.py"), encoding="utf-8") as f:
        tree = ast.parse(f.read())
    found = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "dict":
            kws = {k.arg: k.value for k in node.keywords}
            if "args" in kws and "headless" in kws:
                found.append(kws["args"])
    return found


class BrowserFlags(unittest.TestCase):
    def test_anti_throttle_flags_in_both_modes(self):
        exprs = launch_args_expr()
        self.assertEqual(len(exprs), 1)
        expr = exprs[0]
        for headless in (True, False):
            got = eval(compile(ast.Expression(expr), "args", "eval"),
                       {"args": type("A", (), {"headless": headless})()})
            for flag in ANTI_THROTTLE:
                self.assertIn(flag, got, f"headless={headless} 缺少 {flag}")
            if headless:
                self.assertNotIn("--start-maximized", got)
            else:
                self.assertIn("--start-maximized", got)


if __name__ == "__main__":
    unittest.main()
