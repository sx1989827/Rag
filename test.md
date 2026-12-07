## 闭包与匿名函数的区别

根据《JavaScript 高级程序设计》（第4版），**匿名函数**和**闭包**是两个不同的概念，尽管它们经常一起出现且容易混淆。

### 1. 定义上的本质区别

*   **匿名函数**：指的是没有名称的函数表达式。在 JavaScript 中，函数表达式不需要写出函数名称，这种没有名称的函数被称为匿名函数。[REF_16]
*   **闭包**：指的是那些引用了另一个函数作用域中变量的函数，通常是在嵌套函数中实现的。[REF_5]

简而言之，匿名函数描述的是函数的**命名状态**（是否有名字），而闭包描述的是函数的**作用域特性**（是否捕获并保留了外部变量）。

### 2. 两者之间的关系

书中明确指出：“**匿名函数经常被人误认为是闭包**”。这是因为闭包通常通过返回一个匿名函数来实现，但并非所有匿名函数都是闭包，也并非只有匿名函数才能成为闭包。[REF_5]

*   **匿名函数不一定是闭包**：如果一个匿名函数不引用任何外部作用域的变量，它就不是闭包。例如，立即调用的函数表达式（IIFE）通常是一个匿名函数，但如果它不保留对外部变量的引用，执行完毕后其作用域链即可被销毁，不构成持久的闭包内存占用。[REF_14]
*   **闭包可以是具名函数**：虽然常见的是返回匿名函数形成闭包，但只要一个内部函数引用了外部函数的变量，无论该内部函数是否有名字，都构成了闭包。

### 3. 代码示例对比

以下展示了 `createComparisonFunction` 中的闭包实现，其中返回的是一个匿名函数，但该匿名函数因为引用了外部变量 `propertyName` 而成为了闭包：[REF_5]


```
function createComparisonFunction(propertyName) {
  return function(object1, object2) {
    let value1 = object1[propertyName];
    let value2 = object2[propertyName];
    if (value1 < value2) {
      return -1;
    } else if (value1 > value2) {
      return 1;
    } else {
      return 0;
    }
  };
}
```


而在 IIFE 的例子中，虽然使用了匿名函数，但其主要目的是模拟块级作用域或立即执行，若未产生对外部变量的持久引用，则不涉及典型的闭包内存保留问题：[REF_14]


```
(function() { // 块级作用域 })();
```


### 总结

*   **匿名函数**是一种语法形式（无名字的函数）。
*   **闭包**是一种运行时行为（函数携带了其创建时的词法环境）。
*   二者常结合使用，但不能等同。理解这一区别有助于避免将“没有名字”误解为“具有闭包特性”。

<details>
<summary>References:</summary>

- **[REF_5]** /Users/sunxin/Library/CloudStorage/OneDrive-Personal/ebook/JavaScript高级程序设计（第4版） (马特·弗里斯比 Matt Frisbie，李松峰 译) .pdf· 第10章　函 数 -> 10.14　闭包 ·p.333 · text
- **[REF_14]** /Users/sunxin/Library/CloudStorage/OneDrive-Personal/ebook/JavaScript高级程序设计（第4版） (马特·弗里斯比 Matt Frisbie，李松峰 译) .pdf· 第10章　函 数 -> 10.15　立即调用的函数表达式 ·p.338 · text
- **[REF_16]** /Users/sunxin/Library/CloudStorage/OneDrive-Personal/ebook/JavaScript高级程序设计（第4版） (马特·弗里斯比 Matt Frisbie，李松峰 译) .pdf· 第10章　函 数 -> 10.17　小结 ·p.345 · text

</details>
