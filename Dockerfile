FROM python:3.11-slim

# Install system dependencies
RUN apt-get update && apt-get install -y \
    ffmpeg \
    rclone \
    && rm -rf /var/lib/apt/lists/*

# Set working directory
WORKDIR /app

# Copy requirements
COPY requirements.txt .

# Install Python dependencies
RUN pip install --no-cache-dir -r requirements.txt

# Copy application code
COPY bot.py config.py database.py test_setup.py ./
COPY handlers/ ./handlers/
COPY services/ ./services/
COPY utils/ ./utils/

# Create necessary directories
RUN mkdir -p downloads uploads logs

# Run the bot
CMD ["python", "bot.py"]
