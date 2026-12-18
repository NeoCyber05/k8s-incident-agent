from xml.etree import ElementTree

import pytest

from k8s_incident_agent.telegram_chat.formatting import telegram_html_chunks


def visible_text(chunk):
    return "".join(ElementTree.fromstring(f"<root>{chunk}</root>").itertext())


def test_formats_incident_answer_headings_bold_lists_and_metrics():
    chunks = telegram_html_chunks(
        "### 1. Hiện trạng thiết bị\n"
        "* **Trạng thái:** Tủ CB-01 đã trực tuyến trở lại (`online`).\n"
        "* **Nguồn chính:** `its_cabinet_power_supply_ok = 1.0`.\n\n"
        "---\n\n**Thời gian mất nguồn:** 45 giây."
    )
    assert len(chunks) == 1
    assert "<b>1. Hiện trạng thiết bị</b>" in chunks[0]
    assert "• <b>Trạng thái:</b>" in chunks[0]
    assert "<code>its_cabinet_power_supply_ok = 1.0</code>" in chunks[0]
    assert "**" not in visible_text(chunks[0])
    assert "###" not in visible_text(chunks[0])


def test_code_and_untrusted_html_are_escaped_not_interpreted():
    text = "<script>alert(1)</script> & `**literal** <tag>`\n\n```python\nif x < 2: print('**raw**')\n```"
    chunk = telegram_html_chunks(text)[0]
    assert "&lt;script&gt;" in chunk
    assert "<code>**literal** &lt;tag&gt;</code>" in chunk
    assert "<pre>" in chunk
    assert "if x &lt; 2" in chunk
    assert "<script>" not in chunk
    assert "**raw**" in visible_text(chunk)


@pytest.mark.parametrize("text", ["**" + ("Camera 😀 & " * 700).rstrip() + "**", "```\n" + "<metric> 😀\n" * 700 + "```"], ids=["bold", "code"])
def test_long_formatted_messages_keep_balanced_tags_and_utf16_limit(text):
    chunks = telegram_html_chunks(text)
    assert len(chunks) > 1
    for chunk in chunks:
        visible = visible_text(chunk)
        assert 0 < len(visible.encode("utf-16-le")) // 2 <= 4096
    combined = "".join(visible_text(chunk) for chunk in chunks)
    assert combined.count("😀") == 700
    assert "**" not in combined


def test_nested_lists_links_and_incomplete_streaming_markdown_are_valid():
    chunks = telegram_html_chunks("1. **Nguồn**\n   - *Mất điện*\n2. [Chi tiết](https://example.com/?x=1&y=2)\n\n**đang viết")
    assert "1. <b>Nguồn</b>" in chunks[0]
    assert "• <i>Mất điện</i>" in chunks[0]
    assert '<a href="https://example.com/?x=1&amp;y=2">Chi tiết</a>' in chunks[0]
    assert "**đang viết" in visible_text(chunks[0])


def test_empty_answer_has_no_chunks():
    assert telegram_html_chunks("") == []


def test_nested_list_starts_on_its_own_line():
    chunk = telegram_html_chunks("1. Parent\n   - Child\n2. Next")[0]
    assert "Parent\n  • Child" in visible_text(chunk)


def test_code_is_not_nested_inside_emphasis_heading_link_or_quote_entities():
    chunk = telegram_html_chunks("### **`metric`**\n\n> [**`power < 1`**](https://example.com)")[0]
    root = ElementTree.fromstring(f"<root>{chunk}</root>")
    assert "metric" in visible_text(chunk)
    for element in root.iter():
        if element.tag in {"b", "i", "s", "a", "blockquote"}:
            assert element.find(".//code") is None
            assert element.find(".//pre") is None
