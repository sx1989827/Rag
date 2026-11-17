在 JavaScript 的字符串替换操作（`replace()` 方法）中，`$nn` 是一个特殊的字符序列，用于引用正则表达式匹配结果中的捕获组。

根据 ECMA-262 标准的规定：

*   **含义**：`$nn` 表示匹配第 `nn` 个捕获组的字符串。其中 `nn` 是 01~99 的数字。
*   **示例**：`$01` 是匹配第一个捕获组的字符串，`$02` 是匹配第二个捕获组的字符串，以此类推。
*   **特殊情况**：如果没有对应的捕获组，则值为空字符串。

这一规则主要应用于 `String.prototype.replace()` 方法的第二个参数为字符串时，允许在替换文本中动态插入之前正则表达式匹配到的内容。[REF_4][REF_5]



| 字符序列   | 替换文本                                                                                         |
|:-------|:---------------------------------------------------------------------------------------------|
| $$     | $                                                                                            |
| $&     | 匹配整个模式的子字符串。与 RegExp.lastMatch 相同                                                            |
| $'     | 匹配的子字符串之前的字符串。与 RegExp.rightContext 相同                                                       |
| $`     | 匹配的子字符串之后的字符串。与 RegExp.leftContext 相同                                                        |
| $ n    | 匹配第 n 个捕获组的字符串，其中 n 是 0~9 。比如， $1 是匹配第一个捕获组的字符串， $2 是匹配第二个 捕获组的字符串，以此类推。如果没有捕获组，则值为空字符串      |
| $ nn   | 匹配第 nn 个捕获组字符串，其中 nn 是 01~99 。比如， $01 是匹配第一个捕获组的字符串， $02 是匹配第 二个捕获组的字符串，以此类推。如果没有捕获组，则值为空字符串 |



<details>
<summary>References:</summary>

- **[REF_4]** /Users/sunxin/Library/CloudStorage/OneDrive-Personal/ebook/JavaScript高级程序设计（第4版） (马特·弗里斯比 Matt Frisbie，李松峰 译) .pdf· 第5章　基本引用类型 -> 5.3　原始值包装类型 -> 5.3.3　String ·p.149 · text
- **[REF_5]** /Users/sunxin/Library/CloudStorage/OneDrive-Personal/ebook/JavaScript高级程序设计（第4版） (马特·弗里斯比 Matt Frisbie，李松峰 译) .pdf· 第5章　基本引用类型 -> 5.3　原始值包装类型 -> 5.3.3　String ·p.150 · table

</details>
