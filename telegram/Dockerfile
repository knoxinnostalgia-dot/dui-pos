FROM python:3.12-slim
WORKDIR /app
COPY shop.py .
RUN mkdir -p /data
ENV SHOP_DB=/data/shop.sqlite3
CMD ["python", "-u", "shop.py"]
