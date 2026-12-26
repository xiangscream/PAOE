# 从一次校稿读懂 PAOE

从[术语表](GLOSSARY.md)认识工位、任务和作品。在[同事接手一份稿件的演练](https://github.com/xiangscream/PAOE/blob/system-v0.4.1/README.md#想先读代码)里，先只看问题和结果。

1. **找到原话。** 从 `ENTRY.md` 打开本人工位的待办。单人记录写在任务下面。多人合作时，沿任务里的链接找到同一份稿。
2. **读一条命令。** [源码导读](https://github.com/xiangscream/PAOE/blob/system-v0.4.1/Core/code/paoe/CODE-TOUR.md)从收信讲到交付。你可以先找 `paos.py`，再跟进它调用的实现。
3. **关掉画板。** 用命令读同一件事。回到画板看作品，找出哪些内容来自工作文件，哪些只是画面的布局。

要改源码，在单独的副本和测试项目里试。原工位继续工作。
