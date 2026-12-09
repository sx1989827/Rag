import asyncio
from concurrent.futures import ProcessPoolExecutor

from source.rag import Rag
from source.types import OutputItemType


def run_prepare(path:str):
    asyncio.run(Rag().prepare(path))
async def run():
    # pool=ProcessPoolExecutor(max_workers=1,max_tasks_per_child=1)
    # loop=asyncio.get_running_loop()
    #
    # await asyncio.gather(*[loop.run_in_executor(pool,run_prepare,path) for path in ['/Users/sunxin/Library/CloudStorage/OneDrive-Personal/ebook/JavaScript高级程序设计（第4版） (马特·弗里斯比 Matt Frisbie，李松峰 译) .pdf','/Users/sunxin/Library/CloudStorage/OneDrive-Personal/ebook/从零构建大模型（True PDF，官方原版）.pdf','/Users/sunxin/Downloads/屌丝传（续）_完整长篇第二稿_扩写修订版.pdf','/Users/sunxin/Downloads/约会学 (男士篇) 泳湿小狗 _ PDF.pdf','/Users/sunxin/Downloads/thesis.pdf']])
    # pool.shutdown()
    obj = Rag()
    #await obj.prepare('/Users/sunxin/Downloads/《屌丝传》（全本七十六章）.pdf')
    async for content in obj.question("js里面闭包是什么意思呢?"):
        if content.type==OutputItemType.ANSWER:
            with open("test1.md", "w", encoding="utf-8") as f:
                f.write(content.content)
    async for content in obj.question("它和匿名函数又有什么区别呢?"):
        if content.type==OutputItemType.ANSWER:
            with open("test.md", "w", encoding="utf-8") as f:
                f.write(content.content)
if __name__ == "__main__":
    asyncio.run(run())
