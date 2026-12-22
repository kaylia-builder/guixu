on run
    set appPath to POSIX path of (path to me)
    try
        do shell script "cd " & quoted form of appPath & " && cd .. && /bin/sh scripts/start_web.sh"
    on error reason
        display alert "归墟未能启动" message reason as warning
    end try
end run
