FROM node:20-slim

# Environment variables
ENV BOT_TOKEN="" \
    PORT=7860 \
    NODE_ENV=production

# Install system dependencies including ffmpeg and python
RUN apt-get update && apt-get install -y \
    python3 \
    python3-pip \
    ffmpeg \
    curl \
    && rm -rf /var/lib/apt/lists/*

# Set working directory
WORKDIR /app

# Copy package.json first for layer caching
COPY package.json ./

# Install Node.js dependencies
RUN npm install --production

# Copy source code
COPY . .

# Install Python dependencies (shazamio and others)
RUN python3 -m pip install --no-cache-dir shazamio

# ---------- Create non-root user ----------
RUN useradd -m botuser
USER botuser

# ---------- Expose port for Hugging Face Space ----------
# Port 7860 is the default HF Space port for the Express healthcheck
EXPOSE 7860

# ---------- Healthcheck for HF Space ----------
HEALTHCHECK --interval=30s --timeout=3s --start-period=5s --retries=3 \
  CMD curl -f http://localhost:7860/health || exit 1

# ---------- Start script ----------
# Start Express server for healthcheck in background
# This ensures HF Space doesn't mark the container as "zombie"
CMD ["node", "server.js"]