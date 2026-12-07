## 闭包的定义

在 JavaScript 中，**闭包（closure）**指的是那些引用了另一个函数作用域中变量的函数，通常是在嵌套函数中实现的。匿名函数经常被人误认为是闭包，但只有当内部函数引用了外部函数的变量时，才构成闭包。[REF_2]

例如，`createComparisonFunction()` 函数返回一个匿名函数，该匿名函数引用了外部函数的变量 `propertyName`。即使这个内部函数被返回并在其他地方使用，它仍然引用着那个变量，因为内部函数的作用域链包含 `createComparisonFunction()` 函数的作用域。[REF_2]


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


## 闭包与作用域链

理解闭包的关键在于理解**作用域链**。在调用一个函数时，会为这个函数调用创建一个执行上下文，并创建一个作用域链。外部函数的活动对象是内部函数作用域链上的第二个对象。这个作用域链一直向外串起了所有包含函数的活动对象，直到全局执行上下文才终止。[REF_2]

以全局函数 `compare()` 为例，其执行上下文的作用域链中有两个变量对象：局部变量对象和全局变量对象。图 10-1 展示了这种关系：


```
function compare(value1, value2) {
  if (value1 < value2) {
    return -1;
  } else if (value1 > value2) {
    return 1;
  } else {
    return 0;
  }
}
```





![](img/JavaScript%E9%AB%98%E7%BA%A7%E7%A8%8B%E5%BA%8F%E8%AE%BE%E8%AE%A1%EF%BC%88%E7%AC%AC4%E7%89%88%EF%BC%89%20%28%E9%A9%AC%E7%89%B9%C2%B7%E5%BC%97%E9%87%8C%E6%96%AF%E6%AF%94%20Matt%20Frisbie%EF%BC%8C%E6%9D%8E%E6%9D%BE%E5%B3%B0%20%E8%AF%91%29%20.pdf_662bbd63bc5918da.png)




对于闭包而言，在一个函数内部定义的函数会把其包含函数的活动对象添加到自己的作用域链中。因此，在 `createComparisonFunction()` 函数中，匿名函数的作用域链中实际上包含 `createComparisonFunction()` 的活动对象。图 10-2 展示了以下代码执行后的结果：


```
let compare = createComparisonFunction('name');
let result = compare({
  name: 'Nicholas'
}, {
  name: 'Matt'
});
```





![](img/JavaScript%E9%AB%98%E7%BA%A7%E7%A8%8B%E5%BA%8F%E8%AE%BE%E8%AE%A1%EF%BC%88%E7%AC%AC4%E7%89%88%EF%BC%89%20%28%E9%A9%AC%E7%89%B9%C2%B7%E5%BC%97%E9%87%8C%E6%96%AF%E6%AF%94%20Matt%20Frisbie%EF%BC%8C%E6%9D%8E%E6%9D%BE%E5%B3%B0%20%E8%AF%91%29%20.pdf_91de32ff498d437a.png)




## 闭包的内存特性

在 `createComparisonFunction()` 返回匿名函数后，它的作用域链被初始化为包含 `createComparisonFunction()` 的活动对象和全局变量对象。这意味着 `createComparisonFunction()` 的活动对象并不能在它执行完毕后销毁，因为匿名函数的作用域链中仍然有对它的引用。只有当匿名函数被销毁后，`createComparisonFunction()` 的活动对象才会被销毁。[REF_6]

例如，创建的比较函数被保存在变量 `compareNames` 中。把 `compareNames` 设置为等于 `null` 会解除对函数的引用，从而让垃圾回收程序可以将内存释放掉。[REF_7]


```
let compareNames = createComparisonFunction('name'); // 调用函数 let result = compareNames({ name: 'Nicholas' }, { name: 'Matt' }); // 解除对函数的引用，这样就可以释放内存了 compareNames = null;
```



需要注意的是，因为闭包会保留它们包含函数的作用域，所以比其他函数更占用内存。过度使用闭包可能导致内存过度占用，因此建议仅在十分必要时使用。[REF_7]

## 总结

闭包的核心特征包括：
*   闭包的作用域链中包含自己的一个变量对象，然后是包含函数的变量对象，直到全局上下文的变量对象。
*   通常，函数作用域及其中的所有变量在函数执行完毕后都会被销毁。
*   闭包在被函数返回之后，其作用域会一直保存在内存中，直到闭包被销毁。[REF_13]

<details>
<summary>References:</summary>

- **[REF_2]** /Users/sunxin/Library/CloudStorage/OneDrive-Personal/ebook/JavaScript高级程序设计（第4版） (马特·弗里斯比 Matt Frisbie，李松峰 译) .pdf· 第10章　函 数 -> 10.14　闭包 ·p.333 · text
- **[REF_3]** /Users/sunxin/Library/CloudStorage/OneDrive-Personal/ebook/JavaScript高级程序设计（第4版） (马特·弗里斯比 Matt Frisbie，李松峰 译) .pdf· 第10章　函 数 -> 10.14　闭包 ·p.335 · image
- **[REF_5]** /Users/sunxin/Library/CloudStorage/OneDrive-Personal/ebook/JavaScript高级程序设计（第4版） (马特·弗里斯比 Matt Frisbie，李松峰 译) .pdf· 第10章　函 数 -> 10.14　闭包 ·p.335 · image
- **[REF_6]** /Users/sunxin/Library/CloudStorage/OneDrive-Personal/ebook/JavaScript高级程序设计（第4版） (马特·弗里斯比 Matt Frisbie，李松峰 译) .pdf· 第10章　函 数 -> 10.14　闭包 ·p.336 · text
- **[REF_7]** /Users/sunxin/Library/CloudStorage/OneDrive-Personal/ebook/JavaScript高级程序设计（第4版） (马特·弗里斯比 Matt Frisbie，李松峰 译) .pdf· 第10章　函 数 -> 10.14　闭包 ·p.336 · text
- **[REF_13]** /Users/sunxin/Library/CloudStorage/OneDrive-Personal/ebook/JavaScript高级程序设计（第4版） (马特·弗里斯比 Matt Frisbie，李松峰 译) .pdf· 第10章　函 数 -> 10.17　小结 ·p.345 · text

</details>
