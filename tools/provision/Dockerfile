FROM python:3.12-slim
WORKDIR /app
COPY --from=release . firmware/
COPY tools/provision/release_server.py tools/provision/firmware_bundle.py ./
ENV FLORABOT_FIRMWARE_DIR=/app/firmware FLORABOT_FIRMWARE_BIND=0.0.0.0 FLORABOT_FIRMWARE_PORT=8780
USER 65532:65532
EXPOSE 8780
CMD ["python", "release_server.py"]
