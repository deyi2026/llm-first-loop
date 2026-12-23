from llm_loop.terminal.markdown import IncrementalMarkdown


def test_finish_flushes_unclosed_fence_body(capsys):
    md = IncrementalMarkdown(width=80)
    md.feed("```python\nprint('hello')\n")
    md.finish()
    assert "print('hello')" in capsys.readouterr().out


class _Tty:
    encoding = "utf-8"
    width = 80

    def __init__(self):
        self.chunks: list[str] = []

    def isatty(self):
        return True

    def write(self, text):
        self.chunks.append(text)

    def flush(self):
        pass

    def getvalue(self):
        return "".join(self.chunks)


def test_render_markdown_keeps_no_color_fence_literal(monkeypatch):
    from llm_loop.terminal import markdown as md

    tty = _Tty()
    monkeypatch.setattr(md.sys, "stdout", tty)
    monkeypatch.setattr(md, "_no_color", lambda: True)
    md.render_markdown("```python\nprint('x')\n```\n", width=60)
    out = tty.getvalue()
    assert "```python" in out and "print('x')" in out
    assert out.count("```") >= 2
