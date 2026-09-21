---
name: blog-to-html
description: 将博客、论文、新闻或其他长文转换成面向中文读者的教学可视化单文件 HTML。用户提供 URL、Markdown 文件、文章路径或粘贴文本，并要求生成可视化导读或 HTML 时使用。
---

# Blog to HTML

读取并严格执行项目根目录下的 [blog-to-html command](../../../.claude/commands/blog-to-html.md)。该文件是此工作流的唯一规范来源，不要在这里复制或改写它的规则。

## Codex 适配

- 将用户在 `$blog-to-html` 后提供的 URL、文件路径或文本视为 command 的输入。
- command 中的 `Read` 表示使用当前可用的文件读取工具；`WebFetch` 表示使用当前可用的网页访问或搜索工具。
- 保留 command 指定的输出目录，不要因当前仓库路径不同而调整 `data/` 路径。
- command 要求浏览器验证时，使用当前环境可用的浏览器或页面检查工具完成。若环境确实不提供相应工具，完成其余可执行验证，并在交付时明确说明未完成的项目。
- 用户的当次明确要求优先于 command 中的默认行为。
