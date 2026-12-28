"""Read complete task-log paragraphs. Writing the draft never triggers a delivery."""

from dataclasses import dataclass
import re

from paos_guidance import byte_count
from paos_note import ENTRY


@dataclass(frozen=True)
class Paragraph:
    author: str
    via: str
    quote: str
    summary: str
    anchor: str

    @property
    def origin(self) -> str:
        """A Markdown quotation also introduces forwarded letters. Credit the source."""
        if self.anchor.startswith(('m-', 'x-')) or re.search('来信|邮件|转交信|收信|收件|mail', self.via, re.I):
            return '同事来信'
        if '画板' in self.via:
            return '画板批注'
        if re.match(r'^(?:ZRX|Human)(?:\s|原会话|原话|$)|^用户原话', self.via, re.I):
            return 'ZRX 原话'
        if self.via == '原会话' and self.anchor.lower().startswith('zrx-'):
            return 'ZRX 原话'
        return '原稿引用'

    @property
    def direct(self) -> bool:
        return bool(self.quote and self.origin != '同事来信')

    def line(self) -> str:
        """Only show a colleague's heading or first line, never the body of a letter."""
        if self.origin == '同事来信':
            title = self.via
        elif ' · ' in self.via:
            title = self.via.partition(' · ')[2]
        else:
            title = self.summary or self.via
        return f'{self.author} · {title[:42]} · ^{self.anchor}'


def paragraphs(text: str) -> list[Paragraph]:
    """Only a final block ID closes an entry. A partly written tail stays pending."""
    starts = [m.start() for m in ENTRY.finditer(text)]
    result = []
    for start, end in zip(starts, starts[1:] + [len(text)]):
        block = text[start:end].rstrip()
        head, _, body = block.partition('\n')
        fields = head.split(' · ')
        lines = body.strip().splitlines()
        if len(fields) < 3 or not lines or not re.fullmatch(r'\^[\w.-]+', lines[-1]):
            continue
        anchor = lines.pop()[1:]
        quote = []
        for line in lines:
            if not line.startswith('>'):
                break
            quote.append(line[1:].removeprefix(' '))
        prompt = '\n'.join(quote).strip()
        via = ' · '.join(fields[1:-1])
        # task log accepts literal input. A mistaken @file is not the user's words.
        if re.match(r'^@(?:[a-zA-Z]:[\\/]|/|\\\\)', prompt):
            prompt = ''
            via = '文件引用'
            summary = '原稿只给了文件位置，待作者补原句'
        else:
            summary = next((v.strip() for v in lines[len(quote):] if v.strip()), '')
        result.append(Paragraph(fields[-1].strip(), via, prompt,
                                summary, anchor))
    return result


def after(text: str, position: dict | None, owners: set[str]) -> list[Paragraph]:
    """Keep a separate position for each reader. Own work cannot consume an earlier quote."""
    entries = paragraphs(text)
    if position is None:
        return [p for p in entries if p.author not in owners]
    matches = [i for i, p in enumerate(entries) if p.anchor == position['anchor']]
    if len(matches) != 1:
        raise ValueError('上次块号缺失或重复，请核对原稿并用 mint shared-start 重选起点')
    return [p for p in entries[matches[0]+1:] if p.author not in owners]


def render(where: str, items: list[Paragraph], budget: int) -> str:
    """Spend the byte budget on original words before the colleague index.

    A range is one explicit invitation to read the original, not an assertion
    that anyone has read or accepted the underlying work.
    """
    direct = [p for p in reversed(items) if p.direct]
    peers = [p for p in items if not p.direct]
    # Put the newest user instruction first, then fit the shorter ones.
    # A long quote can fall back to its anchor but cannot displace a short one.
    direct.sort(key=lambda p: p.origin != 'ZRX 原话')
    index = '同稿动态 · ' + ' ｜ '.join(p.line() for p in peers) if peers else ''
    if index and byte_count(index) > 390:
        index = f'同稿动态 {len(peers)} 段 · ^{peers[0].anchor} 至 ^{peers[-1].anchor}'
    quotes = [f'{p.origin} · {p.author} 记录 · ^{p.anchor}\n' +
              '\n'.join('> '+line for line in p.quote.splitlines()) for p in direct]

    def format_text():
        return '\n'.join(v for v in [where, *quotes, index] if v)

    if byte_count(format_text()) > budget and peers:
        index = f'同稿动态 {len(peers)} 段 · ^{peers[0].anchor} 至 ^{peers[-1].anchor}'
    if byte_count(format_text()) > budget and direct:
        def remaining(indices):
            hidden = [p for j, p in enumerate(direct) if j not in indices]
            if not hidden:
                return []
            if len(hidden) == 1:
                item = hidden[0]
                return [f'回原稿补读 · {item.origin} · ^{item.anchor}']
            omitted = set(hidden)
            ordered = [p for p in items if p in omitted]
            count = sum(p.origin == 'ZRX 原话' for p in ordered)
            return [f'请沿原稿补读 {len(hidden)} 段引用（含 {count} 段 ZRX 原话）'
                    f' · ^{ordered[0].anchor} 至 ^{ordered[-1].anchor}']

        # Reserve the latest user quote first. For the remaining space prefer
        # shorter whole quotes from the same source class over fragments.
        full, keep = quotes, set()
        quotes = remaining(keep)
        order = sorted(range(1, len(full)), key=lambda i: (
            direct[i].origin != 'ZRX 原话', byte_count(full[i])))
        for i in [0, *order]:
            if byte_count(full[i]) > budget:
                continue
            selected = keep | {i}
            previous = quotes
            quotes = [full[j] for j in sorted(selected)] + remaining(selected)
            if byte_count(format_text()) <= budget:
                keep = selected
            else:
                quotes = previous
    message = format_text()
    return message if byte_count(message) <= budget else ''
