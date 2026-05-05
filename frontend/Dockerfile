# Step 1: Use Node.js
FROM node:18

# Step 2: Set working directory
WORKDIR /app

# Step 3: Copy dependency files
COPY package*.json ./

# Step 4: Install dependencies
RUN npm install

# Step 5: Copy app source code
COPY . .

# Step 6: Expose React port
EXPOSE 3000

# Step 7: Start React app
CMD ["npm", "start"]
