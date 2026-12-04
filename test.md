根据提供的参考资料，`requestMediaKeySystemAccess()` 是 `navigator` 对象的一个方法。它的作用是**返回一个期约（Promise），该期约解决为 `MediaKeySystemAccess` 对象**。

| 属性/方法               | 说 明                                                   |
|:--------------------|:------------------------------------------------------|
| activeVrDisplays    | 返回数组，包含ispresenting属性为true的VRDisplay实例                |
| appCodeName         | 即使在非Mozilla浏览器中也会返回"Mozilla"                          |
| appName             | 浏览器全名                                                 |
| appVersion          | 浏览器版本。通常与实际的浏览器版本不一致                                  |
| battery             | 返回暴露Battery Status API的BatteryManager对象               |
| buildId             | 浏览器的构建编号                                              |
| connection          | 返回暴露Network Information API的NetworkInformation对象      |
| cookieEnabled       | 返回布尔值，表示是否启用了 cookie                                  |
| credentials         | 返回暴露Credentials Management API的CredentialsContainer对象 |
| deviceMemory        | 返回单位为GB的设备内存容量                                        |
| doNotTrack          | 返回用户的"不跟踪"（do-not-track）设置                            |
| geolocation         | 返回暴露Geolocation API的Geolocation对象                     |
| getVRDisplays()     | 返回数组，包含可用的每个VRDisplay实例                               |
| getUserMedia()      | 返回与可用媒体设备硬件关联的流                                       |
| hardwareConcurrency | 返回设备的处理器核心数量                                          |
| javaEnabled         | 返回布尔值，表示浏览器是否启用了 Java                                 |
| language            | 返回浏览器的主语言                                             |
| languages           | 返回浏览器偏好的语言数组                                          |
| locks                         | 返回暴露Web Locks API的LockManager对象                |
| mediaCapabilities             | 返回暴露Media Capabilities API的MediaCapabilities对象 |
| mediaDevices                  | 返回可用的媒体设备                                      |
| maxTouchPoints                | 返回设备触摸屏支持的最大触点数                                |
| mimeTypes                     | 返回浏览器中注册的MIME类型数组                              |
| onLine                        | 返回布尔值，表示浏览器是否联网                                |
| oscpu                         | 返回浏览器运行设备的操作系统和（或）CPU                          |
| permissions                   | 返回暴露Permissions API的Permissions对象              |
| platform                      | 返回浏览器运行的系统平台                                   |
| plugins                       | 返回浏览器安装的插件数组。在 IE中，这个数组包含页面中所有<embed>元素        |
| product                       | 返回产品名称（通常是"Gecko"）                             |
| productSub                    | 返回产品的额外信息（通常是Gecko的版本）                         |
| registerProtocolHandler()     | 将一个网站注册为特定协议的处理程序                              |
| requestMediaKeySystemAccess() | 返回一个期约，解决为MediaKeySystemAccess对象               |
| sendBeacon()                  | 异步传输一些小数据                                      |
| serviceWorker                 | 返回用来与ServiceWorker实例交互的ServiceWorkerContainer  |
| share()                       | 返回当前平台的原生共享机制                                  |
| storage                       | 返回暴露Storage API的StorageManager对象               |
| userAgent                     | 返回浏览器的用户代理字符串                                  |
| vendor                        | 返回浏览器的厂商名称                                     |
| vendorSub                     | 返回浏览器厂商的更多信息                                   |
| vibrate()                     | 触发设备振动                                         |
| webdriver                     | 返回浏览器当前是否被自动化程序控制                              |

[REF_2]



`navigator` 对象实现了多个接口定义的属性和方法，通常用于确定浏览器的类型及系统能力。[REF_1][REF_3]

<details>
<summary>References:</summary>

- **[REF_1]** /Users/sunxin/Library/CloudStorage/OneDrive-Personal/ebook/JavaScript高级程序设计（第4版） (马特·弗里斯比 Matt Frisbie，李松峰 译) .pdf· 第12章　BOM -> 12.3　navigator对象 ·p.399 · text
- **[REF_2]** /Users/sunxin/Library/CloudStorage/OneDrive-Personal/ebook/JavaScript高级程序设计（第4版） (马特·弗里斯比 Matt Frisbie，李松峰 译) .pdf· 第12章　BOM -> 12.3　navigator对象 ·p.399 · table
- **[REF_3]** /Users/sunxin/Library/CloudStorage/OneDrive-Personal/ebook/JavaScript高级程序设计（第4版） (马特·弗里斯比 Matt Frisbie，李松峰 译) .pdf· 第12章　BOM -> 12.3　navigator对象 ·p.400 · text

</details>
