# 一生一议 (OSOP) · 公开实验工程

推荐使用 Ubuntu 22.04 或 WSL 2 中的 Ubuntu 22.04。在 Linux 用户主目录解压，用普通账号运行。安装依赖需管理员权限。

```bash
sudo apt update
sudo apt install -y build-essential python3 bubblewrap util-linux unzip
bash check-env.sh
make -f Lab.mk -j2
bash run.sh test
bash run.sh basic
bash run.sh weak
bash run.sh mobile
bash run.sh datacenter
bash run.sh satellite
bash run.sh all
```

- make 编译本地收发程序。test 运行默认模板的协议、路径和 ACK 回归测试，包含对具体默认策略的断言。修改策略后个别断言可能变化，正式正确性检查以评测报告为准。
- basic 运行 20 秒基础网络。后四种环境各运行一个公开用例。all 依次运行上述五项，链路实测共 340 秒，另需编译、统计及必要补测的时间。
- 每次运行在临时目录重新编译当前源码，使用与平台相同的公开时间表、隔离乱序进程和链路模拟器。报告、调试输出和曲线位于 results 目录。网络环境相同，主机调度仍可能影响结果。
- 学生代码使用 C++11。一般编译警告不会阻止运行或直接扣分。非 void 函数遗漏返回值等错误仍需修正。新增成员变量时请主动设置初值。旧版工程请保留自己的模块文件，解压新版后再复制到 datagrump 目录。
- 打开 report.html，比较有效吞吐、排队、丢包、重传及超时。report.json 提供详细数据。运行公开用例时，编译警告会显示在终端，并与程序输出一起保存在各用例的 debug.log 中。网页端可在「历史记录 → 查看日志」中查看。基础练习不计分，其他结果仅作调试参考。正式评测在线运行三份独立用例。
- 五个公开用例均记录发送端窗口、在途报文、平滑 RTT、RTO 和接收端乱序缓存。卫星用例分路径展示。每轮 metrics 中的 sender_samples 和 receiver_samples 仅供分析，按序号对照两端，采样条数不能代替整轮计数。发送端 path 为 0 或 1，对应 A、B。other 保存同一时刻另一条路径的状态。
- 只需提交 datagrump 中修改的 controller、scheduler、loss_recovery、reorder 的 .cc 和 .hh 文件。网页上传支持按模块选文件，ZIP 根目录只能放上述源码。请勿上传整个实验工程。详见 guide.md。
