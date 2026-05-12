"""审批指纹 / 默认 allowlist 测试

回归 hermes-style 修复：
- cd && rm __pycache__ && python -m pytest 不应 family=rm（致命授权）
- venv 路径归一化（/path/.venv/bin/python → 'python'）
- 'python -m pytest' 在 default allowlist 中
"""
import pytest


# ---- _meaningful_segment ----

def test_segment_skips_cd_and_cleanup_rm():
    from arh.runtime.allow_rules import _meaningful_segment
    cmd = (
        "cd /tmp/test_project3 "
        "&& rm -rf config/__pycache__ __pycache__ tests/__pycache__ "
        "&& /tmp/.venv/bin/python -m pytest tests/ -v"
    )
    seg = _meaningful_segment(cmd)
    assert "python -m pytest" in seg
    assert "cd " not in seg
    assert "__pycache__" not in seg


def test_segment_skips_cd_and_echo():
    from arh.runtime.allow_rules import _meaningful_segment
    seg = _meaningful_segment("cd /tmp && echo start && tar xzf foo.tar.gz")
    assert seg.startswith("tar"), seg


def test_segment_keeps_rm_when_target_is_not_cache():
    """rm /important/path 不应被跳过 —— 必须当成真命令保留"""
    from arh.runtime.allow_rules import _meaningful_segment
    seg = _meaningful_segment("rm -rf /home/me/important_data")
    assert seg.startswith("rm"), seg


# ---- fingerprint_family ----

def test_fingerprint_family_python_m_pytest():
    """python -m pytest 应该是 'family:python -m pytest'，
    不应退化成 'family:python'（太宽会授权所有 python 调用）"""
    from arh.runtime.allow_rules import fingerprint_family
    fam = fingerprint_family("/path/.venv/bin/python -m pytest tests/ -v")
    assert fam == "family:python -m pytest", fam


def test_fingerprint_family_python_app_py():
    """python app.py 应该是 'family:python app.py'"""
    from arh.runtime.allow_rules import fingerprint_family
    fam = fingerprint_family("/path/.venv/bin/python app.py --foo bar")
    assert fam == "family:python app.py", fam


def test_fingerprint_family_pip_install():
    from arh.runtime.allow_rules import fingerprint_family
    fam = fingerprint_family("/path/.venv/bin/pip install pydantic-settings -q")
    assert fam == "family:pip install", fam


def test_fingerprint_family_does_NOT_become_rm_for_chained_cleanup():
    """关键回归：cd && rm __pycache__ && X 的 family 必须是 X，
    不是 rm（否则会一键授权所有 rm）"""
    from arh.runtime.allow_rules import fingerprint_family
    cmd = (
        "cd /tmp && rm -rf __pycache__ "
        "&& /path/.venv/bin/python -m pytest tests/"
    )
    fam = fingerprint_family(cmd)
    assert fam != "family:rm", f"危险：fingerprint 是 {fam}，会授权所有 rm 命令！"
    assert "rm" not in fam.split(":", 1)[-1], f"family={fam} 不应包含 rm"


# ---- DEFAULT_ALLOWLIST + ApprovalGate.is_allowlisted ----

def test_allowlist_passes_python_m_pytest_via_venv():
    from arh.runtime.approval import ApprovalGate
    g = ApprovalGate()
    assert g.is_allowlisted(
        "cd /tmp && rm -rf __pycache__ && /path/.venv/bin/python -m pytest tests/"
    )


def test_allowlist_includes_pip_install():
    """Currently `pip install` IS in the default allowlist.

    Note: the code comment says pip install can run arbitrary code via
    setup.py / build hooks and 'should not be auto-allowed', but the
    DEFAULT_ALLOWLIST entries `python -m pip` / `pip install` make it
    pass. This test documents the *current* behavior; tightening it
    requires both updating DEFAULT_ALLOWLIST and the related comment.
    """
    from arh.runtime.approval import ApprovalGate
    g = ApprovalGate()
    assert g.is_allowlisted("/path/.venv/bin/pip install pydantic-settings -q")


def test_allowlist_passes_python_app_py():
    from arh.runtime.approval import ApprovalGate
    g = ApprovalGate()
    assert g.is_allowlisted("cd /home && python app.py")


def test_allowlist_blocks_unknown_command():
    from arh.runtime.approval import ApprovalGate
    g = ApprovalGate()
    assert not g.is_allowlisted("malicious_unknown_binary --do-bad-thing")


def test_dangerous_pattern_still_intercepts_rm_root():
    """不要因为放宽 allowlist 而漏过 rm -rf / 这种危险命令"""
    from arh.runtime.approval import ApprovalGate
    g = ApprovalGate()
    assert g.is_dangerous("rm -rf /") is not None
    assert g.is_dangerous("rm -rf /*") is not None


# ---- Token normalization ----

def test_normalize_venv_python_to_bare():
    from arh.runtime.allow_rules import _normalize_token
    assert _normalize_token("/some/.venv/bin/python") == "python"
    assert _normalize_token("/usr/bin/python3.11") == "python"
    assert _normalize_token("python") == "python"
    # 非解释器路径取 basename
    assert _normalize_token("/usr/local/bin/foo") == "foo"
