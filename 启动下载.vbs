Set sh = CreateObject("WScript.Shell")
py = "F:\pyenvs\douyin\Scripts\python.exe"
wd = "G:\Users\Administrator\Documents\deepseek-harness\default-workspace\重建车间"
cmdline = """" & py & """ ""抖音挂机下载.py"" --ids-file ""数据\清单_两夹_20261028.json"" --no-stt --item-timeout 120 --fail-abort 40 >> ""日志\两夹_下载_20261028.log"" 2>&1"
sh.CurrentDirectory = wd
sh.Run "cmd /c " & cmdline, 0, False
