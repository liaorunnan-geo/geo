FROM python:3.12-slim

WORKDIR /srv

# 服务器在国内，pip 使用清华镜像加速
COPY app/requirements.txt /srv/app/requirements.txt
RUN pip install --no-cache-dir -i https://pypi.tuna.tsinghua.edu.cn/simple \
    -r /srv/app/requirements.txt

COPY app /srv/app

EXPOSE 8000

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
