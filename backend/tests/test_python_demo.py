import pytest

from backend.app.python_demo import run_python_demo


@pytest.mark.parametrize(('source', 'stdin', 'output'), [
    ('print("Hello World")', '', 'Hello World\n'),
    ('a, b = map(int, input().split())\nprint(a + b)', '3 8\n', '11\n'),
    ('n = int(input())\nprint("Even" if n % 2 == 0 else "Odd")', '2\n', 'Even\n'),
    ('n = int(input())\nf = 1\nfor i in range(1,n+1):\n    f *= i\nprint(f)', '5\n', '120\n'),
    ('n=int(input())\ns=0\nwhile n:\n    s+=n%10\n    n//=10\nprint(s)', '405\n', '9\n'),
    ('n=int(input())\nfor i in range(1,n+1):\n    print("*"*i)', '4\n', '*\n**\n***\n****\n'),
    ('s=input()\nprint(s[::-1])', 'hello\n', 'olleh\n'),
    ('a=list(map(int, input().split()))\nprint(sum(a), max(a))', '1 4 3\n', '8 4\n'),
    ('n=int(input())\nfor i in range(1,3):\n    print(f"{n} x {i} = {n*i}")', '2\n', '2 x 1 = 2\n2 x 2 = 4\n'),
    ('print(f"{8 / 2:.2f}")', '', '4.00\n'),
    ('for i in range(5):\n    if i==2:\n        continue\n    if i==4:\n        break\n    print(i)', '', '0\n1\n3\n'),
    ('s=input().lower()\nc=0\nfor ch in s:\n    if ch in "aeiou":\n        c+=1\nprint(c)', 'HELLO\n', '2\n'),
])
def test_basic_programs(source, stdin, output):
    result = run_python_demo(source, stdin)
    assert (result.verdict, result.output) == ('COMPLETED', output)


@pytest.mark.parametrize('source', [
    'import math', 'open("missing")', 'print((1).__class__)', 'eval("2+2")',
    'def f():\n    return 1\nf()', 'print([x for x in range(5)])',
])
def test_disallowed_python_features_are_not_executed(source):
    assert run_python_demo(source, '').verdict == 'UNSUPPORTED_EVALUATOR'


@pytest.mark.parametrize('source', [
    'while True:\n    pass', 'print(2 ** 1000000000)', 'print("x" * 1000000000)',
    'print(list(range(1000000000)))', 'print([1] * 1000000000)',
    'print(' + '1+' * 2000 + '1)',
])
def test_resource_bounds(source):
    assert run_python_demo(source, '').verdict in {'TIME_LIMIT_EXCEEDED', 'COMPILATION_ERROR'}


def test_output_limits_and_errors():
    assert run_python_demo('for i in range(512):\n    print("x"*100)', '').verdict == 'OUTPUT_LIMIT_EXCEEDED'
    assert run_python_demo('print(1/0)', '').verdict == 'RUNTIME_ERROR'
    assert run_python_demo('print(', '').verdict == 'COMPILATION_ERROR'
    assert run_python_demo('print(input())', '').verdict == 'RUNTIME_ERROR'
