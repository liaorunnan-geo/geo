FROM python:3.12-slim

WORKDIR /srv

# 中文字体：封面制作子Agent（cover_maker）渲染中文封面图依赖
RUN apt-get update && apt-get install -y --no-install-recommends fonts-wqy-microhei \
    && rm -rf /var/lib/apt/lists/*

# 服务器在国内，pip 使用清华镜像加速
COPY app/requirements.txt /srv/app/requirements.txt
RUN pip install --no-cache-dir -i https://pypi.tuna.tsinghua.edu.cn/simple \
    -r /srv/app/requirements.txt

COPY app /srv/app

EXPOSE 8000

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
