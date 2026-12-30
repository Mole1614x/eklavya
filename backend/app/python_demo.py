"""Small, bounded interpreter for introductory Python syntax (not CPython).

No eval, exec, import, arbitrary attribute access, or user-defined callables.
Only public console samples are evaluated. This is not a production sandbox.
"""
import ast
import math
import operator
import re
import time
from dataclasses import dataclass

MAX_SOURCE = 4096
MAX_TEXT = 4096
MAX_ITEMS = 512
MAX_STEPS = 8000
MAX_OUTPUT = 8192


class DemoUnsupported(Exception):
    pass


class DemoLimit(Exception):
    pass


class DemoOutputLimit(Exception):
    pass


class BreakLoop(Exception):
    pass


class ContinueLoop(Exception):
    pass


@dataclass(frozen=True)
class DemoResult:
    verdict: str
    output: str
    execution_ms: int


class Interpreter:
    def __init__(self, stdin: str):
        if len(stdin) > MAX_TEXT:
            raise DemoLimit()
        self.lines = iter(stdin.splitlines())
        self.variables = {}
        self.steps = 0
        self.deadline = time.monotonic() + 0.75
        self.stdout = ""
        self.loop_depth = 0

    def tick(self):
        self.steps += 1
        if self.steps > MAX_STEPS or time.monotonic() > self.deadline:
            raise DemoLimit()

    def bounded(self, value):
        t = type(value)
        if t is int:
            if value.bit_length() > 256:
                raise DemoLimit()
        elif t is float:
            if not math.isfinite(value):
                raise DemoLimit()
        elif t is str:
            if len(value) > MAX_TEXT:
                raise DemoLimit()
        elif t in (list, tuple, range):
            if len(value) > MAX_ITEMS:
                raise DemoLimit()
            if t is not range:
                if any(type(x) not in (int, float, bool, str, type(None)) for x in value):
                    raise DemoUnsupported("Nested collections are unavailable in the demo.")
                if sum(len(x) for x in value if type(x) is str) > MAX_TEXT:
                    raise DemoLimit()
                for x in value:
                    self.bounded(x)
        elif t not in (bool, type(None)):
            raise DemoUnsupported("Only simple numbers, text and flat lists are supported.")
        return value

    def name(self, key):
        if key.startswith("_") or len(key) > 64:
            raise DemoUnsupported("Private names are unavailable in the demo.")

    def block(self, nodes):
        for node in nodes:
            self.statement(node)

    def assign(self, target, value):
        self.tick()
        if isinstance(target, ast.Name):
            self.name(target.id)
            if len(self.variables) >= 64 and target.id not in self.variables:
                raise DemoLimit()
            self.variables[target.id] = self.bounded(value)
        elif isinstance(target, (ast.Tuple, ast.List)):
            if type(value) not in (list, tuple, range, str) or len(value) != len(target.elts):
                raise ValueError("Unpack mismatch")
            for name, element in zip(target.elts, value):
                self.assign(name, element)
        else:
            raise DemoUnsupported("Only variable assignment and unpacking are supported.")

    def statement(self, node):
        self.tick()
        if isinstance(node, ast.Assign):
            value = self.expr(node.value)
            for target in node.targets:
                self.assign(target, value)
        elif isinstance(node, ast.AugAssign) and isinstance(node.target, ast.Name):
            self.assign(node.target, self.binary(node.op, self.expr(node.target), self.expr(node.value)))
        elif isinstance(node, ast.Expr):
            self.expr(node.value)
        elif isinstance(node, ast.If):
            self.block(node.body if self.expr(node.test) else node.orelse)
        elif isinstance(node, (ast.For, ast.While)):
            if node.orelse:
                raise DemoUnsupported("Loop else clauses are unavailable in the demo.")
            self.loop_depth += 1
            try:
                if isinstance(node, ast.For):
                    values = self.expr(node.iter)
                    if type(values) not in (str, list, tuple, range):
                        raise DemoUnsupported("For loops require a string, range or flat list.")
                    iterator = iter(values)
                else:
                    iterator = None
                while True:
                    self.tick()
                    if iterator is not None:
                        try:
                            self.assign(node.target, next(iterator))
                        except StopIteration:
                            break
                    elif not self.expr(node.test):
                        break
                    try:
                        self.block(node.body)
                    except ContinueLoop:
                        continue
                    except BreakLoop:
                        break
            finally:
                self.loop_depth -= 1
        elif isinstance(node, ast.Break) and self.loop_depth:
            raise BreakLoop()
        elif isinstance(node, ast.Continue) and self.loop_depth:
            raise ContinueLoop()
        elif isinstance(node, ast.Pass):
            return
        else:
            raise DemoUnsupported("This Python statement is unavailable in the basic demo.")

    def binary(self, op, left, right):
        if isinstance(op, ast.Pow):
            if type(right) is not int or abs(right) > 64 or type(left) not in (int, float):
                raise DemoLimit()
            return self.bounded(left ** right)
        if isinstance(op, ast.Mult):
            for seq, count in ((left, right), (right, left)):
                if type(seq) in (str, list, tuple):
                    if type(count) is not int or max(count, 0) * len(seq) > (MAX_TEXT if type(seq) is str else MAX_ITEMS):
                        raise DemoLimit()
        # Do not permit percent string formatting (unbounded width specifiers).
        if isinstance(op, ast.Mod) and type(left) is str:
            raise DemoUnsupported("Use basic f-strings instead of percent formatting.")
        funcs = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul,
                 ast.Div: operator.truediv, ast.FloorDiv: operator.floordiv, ast.Mod: operator.mod}
        fn = funcs.get(type(op))
        if fn is None:
            raise DemoUnsupported("This operator is unavailable in the demo.")
        return self.bounded(fn(left, right))

    def expr(self, node):
        self.tick()
        if isinstance(node, ast.Constant):
            return self.bounded(node.value)
        if isinstance(node, ast.Name):
            self.name(node.id)
            return self.variables[node.id]
        if isinstance(node, (ast.List, ast.Tuple)):
            values = [self.expr(x) for x in node.elts]
            return self.bounded(values if isinstance(node, ast.List) else tuple(values))
        if isinstance(node, ast.BinOp):
            return self.binary(node.op, self.expr(node.left), self.expr(node.right))
        if isinstance(node, ast.UnaryOp):
            funcs = {ast.UAdd: operator.pos, ast.USub: operator.neg, ast.Not: operator.not_}
            fn = funcs.get(type(node.op))
            if fn is None:
                raise DemoUnsupported("This unary operator is unavailable in the demo.")
            return self.bounded(fn(self.expr(node.operand)))
        if isinstance(node, ast.BoolOp):
            for value in node.values:
                result = self.expr(value)
                if isinstance(node.op, ast.And) and not result or isinstance(node.op, ast.Or) and result:
                    return result
            return result
        if isinstance(node, ast.Compare):
            left = self.expr(node.left)
            funcs = {ast.Eq: operator.eq, ast.NotEq: operator.ne, ast.Lt: operator.lt, ast.LtE: operator.le,
                     ast.Gt: operator.gt, ast.GtE: operator.ge, ast.In: lambda a,b: a in b, ast.NotIn: lambda a,b: a not in b}
            for op, right_node in zip(node.ops, node.comparators):
                right = self.expr(right_node)
                fn = funcs.get(type(op))
                if fn is None:
                    raise DemoUnsupported("This comparison is unavailable in the demo.")
                if not fn(left, right):
                    return False
                left = right
            return True
        if isinstance(node, ast.IfExp):
            return self.expr(node.body if self.expr(node.test) else node.orelse)
        if isinstance(node, ast.Subscript):
            value = self.expr(node.value)
            if type(value) not in (str, list, tuple, range):
                raise DemoUnsupported("Indexing requires a string or flat collection.")
            sub = node.slice
            index = slice(*(self.expr(x) if x is not None else None for x in (sub.lower, sub.upper, sub.step))) if isinstance(sub, ast.Slice) else self.expr(sub)
            return self.bounded(value[index])
        if isinstance(node, ast.JoinedStr):
            parts = []
            for part in node.values:
                if isinstance(part, ast.Constant) and type(part.value) is str:
                    parts.append(part.value)
                elif isinstance(part, ast.FormattedValue) and part.conversion in (-1, 115):
                    value = self.expr(part.value)
                    if part.format_spec is None:
                        parts.append(str(value))
                    elif isinstance(part.format_spec, ast.JoinedStr) and len(part.format_spec.values) == 1 and isinstance(part.format_spec.values[0], ast.Constant) and re.fullmatch(r"\.[0-6]f", part.format_spec.values[0].value) and type(value) in (int, float):
                        parts.append(format(value, part.format_spec.values[0].value))
                    else:
                        raise DemoUnsupported("Only basic f-strings and .0f to .6f are supported.")
                else:
                    raise DemoUnsupported("This f-string is unavailable in the demo.")
            return self.bounded("".join(parts))
        if isinstance(node, ast.Call):
            return self.call(node)
        raise DemoUnsupported("This Python expression is unavailable in the basic demo.")

    def call(self, node):
        if len(node.args) > 16 or len(node.keywords) > 2 or any(kw.arg is None for kw in node.keywords):
            raise DemoUnsupported("Too many arguments or unsupported unpacking.")
        if isinstance(node.func, ast.Attribute):
            obj = self.expr(node.func.value)
            name = node.func.attr
            if type(obj) is not str or name not in {"split", "strip", "lower", "upper", "isdigit", "isalpha", "count", "startswith", "endswith"} or node.keywords:
                raise DemoUnsupported("Only selected string methods are supported.")
            methods = {"split": str.split, "strip": str.strip, "lower": str.lower, "upper": str.upper,
                       "isdigit": str.isdigit, "isalpha": str.isalpha, "count": str.count,
                       "startswith": str.startswith, "endswith": str.endswith}
            return self.bounded(methods[name](obj, *(self.expr(arg) for arg in node.args)))
        if not isinstance(node.func, ast.Name):
            raise DemoUnsupported("Only built-in demo functions can be called.")
        name = node.func.id
        if name in self.variables:
            raise DemoUnsupported("Calling variables is unavailable in the demo.")
        if name == "map":
            if len(node.args) != 2 or node.keywords or not isinstance(node.args[0], ast.Name) or node.args[0].id not in {"int", "float", "str"} or node.args[0].id in self.variables:
                raise DemoUnsupported("Only map(int/float/str, sequence) is supported.")
            values = self.expr(node.args[1])
            if type(values) not in (str, list, tuple, range) or len(values) > MAX_ITEMS:
                raise DemoLimit()
            fn = {"int": int, "float": float, "str": str}[node.args[0].id]
            return self.bounded([self.bounded(fn(x)) for x in values])
        args = [self.expr(arg) for arg in node.args]
        kwargs = {kw.arg: self.expr(kw.value) for kw in node.keywords}
        if name == "print":
            if set(kwargs) - {"sep", "end"} or any(type(x) is not str for x in kwargs.values()):
                raise DemoUnsupported("Only print sep and end are supported.")
            line = kwargs.get("sep", " ").join(str(x) for x in args) + kwargs.get("end", "\n")
            if len(self.stdout) + len(line) > MAX_OUTPUT:
                raise DemoOutputLimit()
            self.stdout += line
            return None
        if kwargs:
            raise DemoUnsupported("Keyword arguments are unavailable for this function.")
        if name == "input":
            if args:
                raise DemoUnsupported("Use input() without an interactive prompt.")
            try:
                return self.bounded(next(self.lines))
            except StopIteration:
                raise EOFError() from None
        if name == "range":
            if not 1 <= len(args) <= 3 or any(type(x) is not int for x in args):
                raise ValueError("Invalid range")
            return self.bounded(range(*args))
        if name in {"list", "tuple", "sorted"} and args and (type(args[0]) not in (str, list, tuple, range) or len(args[0]) > MAX_ITEMS):
            raise DemoLimit()
        functions = {"int": int, "float": float, "str": str, "bool": bool, "len": len,
                     "abs": abs, "min": min, "max": max, "sum": sum, "sorted": sorted,
                     "list": list, "tuple": tuple}
        if name not in functions:
            raise DemoUnsupported("This function is unavailable in the basic demo.")
        return self.bounded(functions[name](*args))


def run_python_demo(source: str, stdin: str) -> DemoResult:
    started = time.monotonic()
    runner = None
    def result(verdict, output):
        return DemoResult(verdict, output, max(0, int((time.monotonic() - started) * 1000)))
    try:
        if len(source) > MAX_SOURCE:
            raise DemoLimit()
        tree = ast.parse(source, mode="exec")
        if sum(1 for _ in ast.walk(tree)) > 400:
            raise DemoLimit()
        # Reject deeply nested trees before the recursive interpreter traverses them.
        pending = [(tree, 0)]
        while pending:
            node, depth = pending.pop()
            if depth > 30:
                raise DemoLimit()
            pending.extend((child, depth + 1) for child in ast.iter_child_nodes(node))
        runner = Interpreter(stdin)
        runner.block(tree.body)
        return result("COMPLETED", runner.stdout)
    except SyntaxError:
        return result("COMPILATION_ERROR", "Python syntax error.")
    except DemoUnsupported as error:
        return result("UNSUPPORTED_EVALUATOR", str(error))
    except DemoOutputLimit:
        return result("OUTPUT_LIMIT_EXCEEDED", "Demo output limit exceeded.")
    except (DemoLimit, RecursionError, OverflowError):
        return result("TIME_LIMIT_EXCEEDED", "Demo complexity or execution limit exceeded.")
    except (ValueError, TypeError, KeyError, IndexError, ZeroDivisionError, EOFError):
        return result("RUNTIME_ERROR", "The program encountered an invalid operation or input.")
