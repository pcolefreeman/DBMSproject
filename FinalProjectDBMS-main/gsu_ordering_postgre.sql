-- Clean PostgreSQL schema for University Ordering System

-- USERS
CREATE TABLE users (
  userid        SERIAL PRIMARY KEY,
  name          VARCHAR(30)  NOT NULL,
  email         VARCHAR(50)  UNIQUE NOT NULL,
  role          VARCHAR(30)  NOT NULL CHECK (role IN ('student','employee','admin')),
  passwordhash  VARCHAR(255) NOT NULL
);

-- EMPLOYEES (1:1 with users; cascade delete/update)
CREATE TABLE employees (
  employeeuserid INT PRIMARY KEY
    REFERENCES users(userid)
    ON DELETE CASCADE
    ON UPDATE CASCADE,
  jobtitle       VARCHAR(20) NOT NULL
);

-- STATIONS
CREATE TABLE stations (
  stationid   SERIAL PRIMARY KEY,
  stationname VARCHAR(25) NOT NULL
);

-- WORK ASSIGNMENTS
CREATE TABLE worksat (
  employeeuserid INT NOT NULL
    REFERENCES employees(employeeuserid)
    ON DELETE CASCADE
    ON UPDATE CASCADE,
  stationid      INT NOT NULL
    REFERENCES stations(stationid)
    ON DELETE CASCADE
    ON UPDATE CASCADE,
  PRIMARY KEY (employeeuserid, stationid)
);

-- ORDERS (restrict deleting referenced users/stations; set null for employee)
CREATE TABLE orders (
  orderid                SERIAL PRIMARY KEY,
  userid                 INT NOT NULL
    REFERENCES users(userid)
    ON DELETE RESTRICT
    ON UPDATE CASCADE,
  stationid              INT NOT NULL
    REFERENCES stations(stationid)
    ON DELETE RESTRICT
    ON UPDATE CASCADE,
  assignedemployeeuserid INT
    REFERENCES employees(employeeuserid)
    ON DELETE SET NULL
    ON UPDATE CASCADE,
  status                 VARCHAR(30) NOT NULL
    CHECK (status IN ('PLACED','IN_PROGRESS','READY','CANCELLED','PICKED_UP'))
    DEFAULT 'PLACED',
  orderplacedat          TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
  orderstartedat         TIMESTAMP,
  orderreadyat           TIMESTAMP,
  orderpickedupat        TIMESTAMP
);

-- MENU ITEMS
CREATE TABLE menuitems (
  itemid                   SERIAL PRIMARY KEY,
  stationid                INT NOT NULL
    REFERENCES stations(stationid)
    ON DELETE CASCADE
    ON UPDATE CASCADE,
  itemname                 VARCHAR(30) NOT NULL,
  isavailable              BOOLEAN NOT NULL DEFAULT TRUE,
  expectedretrievalseconds INT NOT NULL DEFAULT 120,
  difficultyrank           SMALLINT NOT NULL DEFAULT 3
    CHECK (difficultyrank > 0 AND difficultyrank <= 5)
);

-- ORDER ITEMS (restrict deleting menuitems used historically)
CREATE TABLE orderitems (
  orderid  INT NOT NULL
    REFERENCES orders(orderid)
    ON DELETE CASCADE
    ON UPDATE CASCADE,
  itemid   INT NOT NULL
    REFERENCES menuitems(itemid)
    ON DELETE RESTRICT
    ON UPDATE CASCADE,
  quantity INT NOT NULL,
  PRIMARY KEY (orderid, itemid)
);
